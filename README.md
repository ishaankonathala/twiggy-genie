# 🧞 Twiggy Genie
### Your AI Food Ordering Agent — From Conversation to Checkout

<p align="center">
  <strong>Tell Genie what you're craving. Let it handle the rest.</strong>
</p>

<p align="center">
  <a href="https://twiggy-genie-6m5t.onrender.com/">Live Application</a> ·
  <a href="https://github.com/ishaankonathala/twiggy-genie">GitHub Repository</a>
</p>

---

## 1. Overview

Twiggy Genie is a secure, AI-powered, multi-city food ordering application that transforms natural-language conversations into personalized food orders.

Users can interact with Genie instead of manually navigating restaurant menus. The agent understands conversational requests, remembers user preferences, discovers restaurants, manages shopping carts, previews orders and helps track deliveries.

The application combines:

- A conversational AI agent.
- A Python-based commerce REST API.
- An authenticated Model Context Protocol (MCP) interface.
- Backend-enforced dietary and security guardrails.
- An automated evaluation framework.

**Core principle:** AI can recommend and prepare an order, but the backend controls whether that order is allowed to execute.

## 2. Live Application

**Production URL:** https://twiggy-genie-6m5t.onrender.com/

**Health endpoint:** https://twiggy-genie-6m5t.onrender.com/health

The deployed application serves the web interface, REST API and built-in MCP endpoint from one Python web service.

## 3. Features

| Feature | Description | Status |
|---|---|---|
| User authentication | Signup, login and logout | Implemented |
| User profiles | Address, city, diet, allergens and budget | Implemented |
| Multi-city discovery | Six cities, 120 restaurants | Implemented |
| Menu catalogue | 3,000 seeded dishes | Implemented |
| Restaurant search | Cuisine, price, rating and availability filters | Implemented |
| Shopping cart | Add, remove and update quantities | Implemented |
| Conversational Genie | Natural-language food ordering | Implemented |
| Gemini integration | Optional function calling | Implemented |
| Deterministic fallback | Rule-based agent when Gemini is unavailable | Implemented |
| MCP integration | Authenticated Streamable HTTP interface | Implemented |
| Order preview | Confirmation ID and cart validation | Implemented |
| Order approval | Separate authenticated approval | Implemented |
| High-value approval | Additional approval above ₹2,000 | Implemented |
| Order tracking | Simulated order lifecycle | Implemented |
| SSE streaming | Streaming chat endpoint | Implemented |
| Automated evaluations | 40 sample intents | Implemented |

### Conversational ordering

Examples of supported interactions:

- "Find me spicy vegetarian food under ₹300."
- "No peanuts, please."
- "Make it two."
- "Find something cheaper."
- "Track my order."

Genie maintains user-specific conversational state and uses the saved profile to avoid repeatedly asking for known preferences.

### Personalized profiles

Each user profile supports:

- Name and email.
- Delivery address.
- City and location coordinates.
- Dietary preference: `veg`, `jain`, `eggetarian`, `nonveg`.
- Allergen restrictions.
- Default spending budget.

### Multi-city catalogue

| Catalogue | Count |
|---|---:|
| Cities | 6 |
| Restaurants | 120 |
| Dishes | 3,000 |
| Evaluation intents | 40 |

The catalogue is seeded from project data files, while user-specific commerce data is stored in SQLite.

## 4. Technology Stack

| Component | Technology |
|---|---|
| Backend | Python 3.12 |
| HTTP server | Python standard library |
| Database | SQLite |
| Frontend | HTML, CSS, JavaScript |
| AI model | Google Gemini |
| AI SDK | `google-genai` |
| Agent integration | Function calling |
| Agent fallback | Deterministic rule-based parser |
| Agent connectivity | Model Context Protocol |
| MCP SDK | Official Python `mcp` SDK |
| Communication | REST, JSON-RPC 2.0, Streamable HTTP, SSE |
| Testing | Python unittest |
| Evaluation | Custom intent-based evaluation framework |
| Deployment | Render, Docker |

## 5. REST API Reference

All protected `/api/...` routes require:

`Authorization: Bearer YOUR_TOKEN`

### Authentication

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/signup` | Create a new account |
| POST | `/api/login` | Authenticate an existing account |
| POST | `/api/logout` | Revoke the current access token |
| POST | `/api/eval/token` | Create a fresh evaluation user and token |

### User and profile

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/me` | Retrieve the authenticated user profile |
| POST | `/api/profile` | Update profile preferences |

### Restaurant discovery

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/restaurants` | Search and filter restaurants |
| GET | `/api/restaurants/{restaurant_id}/menu` | Retrieve a restaurant menu |

Supported restaurant query parameters include `q`, `cuisine`, `city`, `veg`, `max_price`, `min_rating` and `max_eta`.

### Cart

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/cart` | Retrieve the current cart |
| POST | `/api/cart/add` | Add a dish |
| POST | `/api/cart/remove` | Remove a dish |
| POST | `/api/cart/update` | Update dish quantity |

### Orders

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/orders` | Retrieve the user's orders |
| POST | `/api/orders/preview` | Preview an order |
| POST | `/api/orders/approve` | Approve a specific preview |
| POST | `/api/orders/approve-high-value` | Approve a high-value order |
| POST | `/api/orders/place` | Place an approved order |
| POST | `/api/orders/{order_id}/track` | Track an order |
| POST | `/api/orders/{order_id}/cancel` | Cancel an eligible order |

### Genie chat

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/chat` | Send a conversational request |
| POST | `/api/chat/stream` | Receive streaming chat events through SSE |

### Health

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Check service health and catalogue counts |

## 6. Model Context Protocol (MCP)

Twiggy Genie exposes its commerce operations through an authenticated Streamable HTTP MCP endpoint.

**Endpoint:** `/mcp`

**Transport:** Streamable HTTP  
**Protocol:** JSON-RPC 2.0  
**Authentication:** Bearer token

### Available MCP tools

The MCP interface exposes eight tools:

| Tool | Description |
|---|---|
| `search_restaurants` | Find restaurants using search criteria |
| `get_menu` | Retrieve restaurant menus |
| `add_to_cart` | Add eligible dishes to the cart |
| `view_cart` | View the current cart |
| `preview_order` | Generate a preview and confirmation ID |
| `place_order` | Place an approved order |
| `track_order` | Retrieve order status |
| `cancel_order` | Cancel an eligible order |

### MCP protocol methods

- `initialize`
- `notifications/initialized`
- `tools/list`
- `tools/call`
- `ping`

### Generate an evaluation token

```bash
curl -X POST https://twiggy-genie-6m5t.onrender.com/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{
    "diet": "veg",
    "allergens": ["peanut"],
    "city": "Bengaluru",
    "budget": 500
  }'
```

Response:

```json
{
  "token": "YOUR_GENERATED_TOKEN"
}
```

Each request creates a fresh evaluation user with the supplied profile.

The returned token can be used as the MCP bearer token.

### Claude Desktop / Cursor configuration

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-genie-6m5t.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_TOKEN"
      }
    }
  }
}
```

Generate a token before connecting. Treat it as a secret and do not commit it to GitHub.

## 7. Authentication and Test Logins

Twiggy Genie does not require predefined demo credentials.

There are two ways to test authentication.

**Option A — Create a normal account**

Use the signup interface or call:

```bash
curl -X POST http://localhost:8000/api/signup \
  -H 'Content-Type: application/json' \
  -d '{
    "email": "demo@example.com",
    "password": "your-test-password",
    "name": "Demo User",
    "city": "Bengaluru",
    "diet": "veg",
    "allergens": ["peanut"],
    "budget": 500
  }'
```

Use the returned token for authenticated API requests.

**Option B — Generate an evaluation user**

Use `/api/eval/token` to generate a fresh test user without registering a normal account.

Example profile:

```json
{
  "diet": "jain",
  "allergens": ["peanut"],
  "city": "Bengaluru",
  "budget": 500
}
```

Tokens are signed and expire according to `TWIGGY_TOKEN_TTL` (default 86,400 seconds). Logout revokes the current token.

## 8. Security and Ordering Guardrails

Guardrails are enforced by the backend, not just by the language model.

### Dietary protection

- Vegetarian profiles cannot add non-vegetarian dishes.
- Jain profiles can add only Jain-friendly vegetarian dishes.
- Eggetarian profiles can add vegetarian and egg dishes.
- Non-vegetarian profiles can access all supported food categories.

### Allergen protection

The backend normalizes allergen names and rejects dishes containing declared allergens.

These checks apply to web requests, the Genie agent and MCP tool calls.

### Restaurant availability

Closed restaurants cannot accept cart additions or new orders.

### Order confirmation

`preview_order` generates a confirmation ID tied to:

- The authenticated user.
- The exact cart hash.
- The order total.
- An expiration time.
- A single-use confirmation record.

An authenticated ordinary approval is required through `/api/orders/approve`.

Changing the cart or profile invalidates the previous preview.

### High-value approval

Orders exceeding ₹2,000 additionally require approval through `/api/orders/approve-high-value`.

The approval is separate from ordinary order approval.

### Prompt-injection protection

Restaurant descriptions are treated as untrusted input. Server-side sanitization prevents restaurant-provided instructions from overriding agent or application restrictions.

## 9. Order Lifecycle

Orders move through the following simulated states:

`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`

The simulator uses `TWIGGY_SIM_SECONDS` to control the duration of each transition.

The ETA calculation considers:

- Dish preparation time.
- Restaurant-to-user distance.
- Estimated travel at 25 km/h.
- Five-minute handover allowance.

## 10. AI Usage Log

Twiggy Genie uses an optional Gemini integration and a deterministic fallback.

| Area | AI usage |
|---|---|
| User intent | Interprets natural-language ordering requests |
| Function calling | Selects and invokes available commerce tools |
| Multi-turn conversation | Uses saved per-user chat state |
| Restaurant discovery | Calls restaurant search functionality |
| Cart management | Executes eligible cart operations |
| Order preview | Uses backend confirmation workflow |
| Safety | Backend validates every operation independently |
| Fallback | Deterministic parser when Gemini is unavailable |

### Gemini integration

Configuration:

```env
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-2.0-flash
```

When configured, Gemini function calling connects the conversational agent to the backend tools.

When the key or SDK call is unavailable, Genie uses `rule_genie_reply()` and reports `mode: "fallback"`.

**Important:** The evaluation results below are from the deterministic evaluation run. They do not represent Gemini model performance or Gemini API latency.

### AI reliability design

The model does not have direct authority to:

- Bypass allergen restrictions.
- Change user authentication.
- Override cart ownership.
- Skip order confirmation.
- Approve high-value orders.
- Execute an order without backend validation.

## 11. Evaluation and Testing

Run the automated evaluation suite:

```bash
python3 evals/run_evals.py
```

The framework runs 40 sample intents using fresh evaluation users and checks expected replies, tool traces and final cart constraints.

### Reported results

| Metric | Result |
|---|---:|
| Intents executed | 40 |
| Successful intents | 40/40 |
| Task success rate | 100% |
| Dietary/allergen cart violations | 0 |
| Average tool calls | 1.95 |
| Average latency | ~13.5 ms |
| Evaluation API cost | ₹0 |

These figures describe the reported deterministic evaluation run.

Machine-readable output:

`evals/results.json`

Generate the JSON report:

```bash
python3 evals/run_evals.py --json
```

Run the unit tests:

```bash
python3 -m unittest discover -s tests -v
```

The test suite covers authentication, token expiry and revocation, dietary restrictions, allergens, closed restaurants, order confirmation, cart isolation, prompt injection and agent behavior.

## 12. Local Installation

### Requirements

- Python 3.12+
- Git
- pip

### Clone the repository

```bash
git clone https://github.com/ishaankonathala/twiggy-genie.git
cd twiggy-genie
```

### Create a virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### Install dependencies

```bash
python3 -m pip install -r requirements.txt
```

### Configure environment variables

Copy `.env.example` to `.env` and configure the values.

```env
PORT=8000
TWIGGY_DB=twiggy.db
TWIGGY_SIM_SECONDS=20
TWIGGY_TOKEN_TTL=86400
TWIGGY_AUTH_SECRET=your-secure-random-secret
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.0-flash
```

Generate a secure authentication secret:

```bash
openssl rand -hex 32
```

Never commit `.env` or expose API credentials.

### Run the application

```bash
python3 app.py
```

Open:

`http://localhost:8000`

### Run tests

```bash
python3 -m unittest discover -s tests -v
python3 evals/run_evals.py
```

## 13. Deployment

Twiggy Genie is deployed on Render.

**Production URL:** https://twiggy-genie-6m5t.onrender.com/

Deployment files:

- `Dockerfile`
- `render.yaml`
- `Procfile`

The Python application reads its listening port from the `PORT` environment variable.

### Production environment

- `TWIGGY_SIM_SECONDS`
- `TWIGGY_TOKEN_TTL`
- `TWIGGY_AUTH_SECRET`
- `GEMINI_API_KEY` (optional)
- `GEMINI_MODEL` (optional)

For persistent SQLite storage, configure a persistent disk and set `TWIGGY_DB` to a path on that disk.

Render's free service does not include persistent disk storage. Its local SQLite data can be lost when the instance restarts or is replaced. The seeded catalogue is loaded from project data files.

Keep the authentication secret stable across deployments.

## 14. Project Structure

```text
twiggy-genie/
│
├── app.py
├── mcp_server.py
│
├── static/
│   └── index.html
│
├── data/
│   └── restaurant and dish catalogue
│
├── evals/
│   ├── run_evals.py
│   └── results.json
│
├── tests/
│   └── test_twiggy.py
│
├── .env.example
├── .gitignore
├── requirements.txt
├── Dockerfile
├── render.yaml
├── Procfile
├── README.md
└── ARCHITECTURE.md
```

## 15. Known Limitations and Future Work

- Free hosting uses ephemeral local storage.
- Order progression is simulated rather than connected to real delivery partners.
- Restaurant and dish information comes from a seeded catalogue.
- Gemini functionality requires a valid API key; deterministic fallback is available.
- Production-scale persistence and external restaurant integrations remain future improvements.

Potential extensions:

- Persistent PostgreSQL storage.
- Real payment gateway integration.
- Live delivery partner integration.
- Voice-based ordering.
- Group ordering and shared carts.
- Multilingual and Hinglish conversations.
- Advanced recommendation models.

---

## Author

**Ishaan Konathala**

AI/ML Engineering · Agentic AI · Backend Development · MCP Integrations

GitHub: https://github.com/ishaankonathala

**Twiggy Genie — Your cravings, understood. Your orders, handled.**
