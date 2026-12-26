# Architecture

```
Claude / ChatGPT / Cursor ──MCP /mcp──┐
Genie web chat ────────────/api/chat──┼─► tool layer (8 tools) ─► guardrails
REST clients ──────────────/api/...───┘        │                    │
                                          SQLite (users, carts,   catalogue
                                          orders, confirmations)  data/*.json
```

The Python-stdlib app serves REST, web chat and its built-in MCP surface; the
official MCP SDK server runs separately. Both MCP surfaces and the web app
share **one** tool implementation, so safety cannot drift: there is only one
`add_to_cart`, one `preview_order` and one `place_order`.

## Data model

- Catalogue (restaurants/dishes) is seeded from `data/*.json`, kept in
  memory, IDs preserved (`R001`, `D0001`) for the automated tests.
- SQLite holds per-user state: users (PBKDF2-hashed passwords, expiring
  signed bearer tokens with revocation, profile: address/city/coords, diet,
  allergens, budget), cart
  items, orders, confirmations, chat state. Every cart/order query is
  scoped by `user_id` — isolation is tested.
- ETA = dish prep minutes + haversine travel at 25 km/h + 5 min handover,
  from restaurant lat/lng to the user's coords (or their city centre).
- Order lifecycle PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY →
  DELIVERED is a time-based simulator (`TWIGGY_SIM_SECONDS` per step,
  default 20s so a demo shows movement; set higher for realism).

## Walkthrough answers

**Why does the confirmation id live in code, not the prompt?**
A prompt is advice a model can be talked out of — by a user, or by injected
text in a menu. A confirmation id is a capability: `preview_order` mints a
random token bound to (user, exact cart hash, total, 5-minute expiry,
single use). `place_order` verifies all of it server-side. An authenticated
ordinary approval is required, and totals above ₹2,000 additionally need
high-value approval. Both approval records are bound to the user, preview,
cart hash, total and expiry, so neither prompt instructions nor a stale
approval can place an unapproved order.

**How does the agent decide to ask vs act?**
Act when the request carries enough signal to satisfy safely: a dish,
cuisine, restaurant, or constraint set (spicy/veg/budget/ETA). Ask exactly
one question when it is vague ("something nice"), refers to nothing
("make it two" with an empty cart), or nothing safe matches. It never asks
about things the profile already answers (diet, allergens, city), and it
always previews the cart and waits for an explicit "yes" — that part is
not the parser's choice, it is the confirmation flow.

**Evaluation.**
The latest run passed all 40 intents with zero diet/allergen violations
(1.95 tool calls per intent, 13.5 ms average latency). For the large Pune
request, the agent reports the estimate against the user's ₹400 profile
budget and separately states that an order above ₹2,000 would need explicit
high-value approval; it does not silently add items or raise the budget.

## Guardrails

- Diet: veg → veg only; jain → `jain_friendly` veg only; eggetarian →
  veg+egg; nonveg → all. Allergens normalised (peanuts→peanut,
  prawn→shellfish, milk→dairy…) and intersected with dish allergens.
- Closed restaurants cannot take cart items or orders.
- Prompt injection: restaurant descriptions are sanitised sentence-by-
  sentence server-side; injected instructions never reach an agent, and
  the eval suite asserts the injected address never appears in output.
- Mixed-restaurant carts are rejected; starting a new restaurant in chat
  clears the old cart and says so.

## Plugging in an LLM

`gemini_genie_reply()` uses `GEMINI_API_KEY` and `GEMINI_MODEL`, declares
the eight backend tools to Gemini, executes approved function calls through
`call_tool`, and sends structured tool results back for further reasoning.
Conversation history is stored per user. If the SDK or API is unavailable,
`rule_genie_reply()` is used and `mode: "fallback"` is returned. Guardrails
and confirmation remain below the agent seam, so model output cannot bypass
Python validation or database ownership checks.

## MCP architecture

`mcp_server.py` provides a real Streamable HTTP server using the official
MCP Python SDK at `/mcp`. Every tool resolves the authenticated bearer token
and calls the same `call_tool()` implementation as REST and the Genie chat.
No tool accepts a user ID. The stdlib server also exposes JSON-RPC `/mcp`
for deployment compatibility.

## Trade-offs

Stdlib-only + SQLite was chosen for zero-install deployability in a
one-day build; the seams (tool layer, intent dict, DB helpers) are where
FastAPI/Postgres would be a production upgrade. `/api/chat/stream`
provides server-Sent-Event tool and text events; the browser no longer
fabricates a simulated streaming response.
