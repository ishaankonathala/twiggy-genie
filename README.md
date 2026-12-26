# Twiggy Genie — System Architecture

## 1. Architecture Overview

Twiggy Genie is structured around a shared Python application and a centralized tool execution layer.

The application exposes three primary interaction surfaces:

1. Web interface and conversational Genie.
2. Commerce REST API.
3. Authenticated MCP Streamable HTTP endpoint.

All three interact with the same backend business logic and guardrails.

```mermaid
flowchart TB
    U[Web User] --> UI[HTML / CSS / JavaScript]
    C[Claude / Cursor / MCP Client] --> MCP[MCP Streamable HTTP /mcp]
    R[REST Client] --> API[Commerce REST API]

    UI --> CHAT[Genie Chat /api/chat]
    UI --> SSE[Chat Streaming /api/chat/stream]

    CHAT --> AGENT[Genie Agent]
    SSE --> AGENT
    MCP --> TOOLS[Shared Tool Execution Layer]
    API --> TOOLS
    AGENT --> TOOLS

    TOOLS --> GUARD[Backend Guardrails]
    GUARD --> DB[(SQLite)]
    GUARD --> CAT[Seeded Catalogue]

    AGENT --> GEMINI[Gemini Function Calling]
    AGENT --> FALLBACK[Deterministic Fallback]
```

The application uses Python's standard-library HTTP server rather than FastAPI. The official MCP SDK implementation is provided separately through `mcp_server.py`.

## 2. Application Components

| Component | Responsibility |
|---|---|
| `app.py` | HTTP server, REST endpoints, Genie agent and built-in MCP surface |
| `mcp_server.py` | Official Python MCP SDK server |
| `static/index.html` | Web interface, chat, tool trace and cart |
| `data/` | Seeded restaurant and dish catalogue |
| `evals/` | Automated intent evaluation |
| `tests/` | Backend security and behavior tests |
| SQLite | User profiles, carts, orders and confirmations |

### Shared execution layer

The REST API, MCP tools and Genie agent use shared backend operations.

This avoids maintaining separate implementations of critical operations such as:

- `add_to_cart`
- `preview_order`
- `place_order`
- `track_order`
- `cancel_order`

The backend validates every operation regardless of which client initiates it.

## 3. Data Model

SQLite stores user-specific state. Restaurant and dish catalogue data is seeded from JSON files and loaded into application memory.

### Entity relationship diagram

```mermaid
erDiagram
    USERS ||--o{ CART_ITEMS : owns
    USERS ||--o{ ORDERS : places
    USERS ||--o{ AUTH_TOKENS : receives
    USERS ||--o{ CONFIRMATIONS : creates
    USERS ||--o| CHAT_STATE : maintains

    USERS {
        string id PK
        string email UK
        string pw_hash
        string name
        string address
        string city
        float lat
        float lng
        string diet
        string allergens
        integer budget
        float created
    }

    CART_ITEMS {
        string user_id PK
        string dish_id PK
        integer qty
    }

    ORDERS {
        string id PK
        string user_id
        string items
        integer total
        string status
        string restaurant_id
        string address
        float placed_at
        integer eta_minutes
        integer cancelled
    }

    CONFIRMATIONS {
        string id PK
        string user_id
        string cart_hash
        integer total
        float expires
        integer used
        integer normal_approved
        integer high_value_approved
    }

    AUTH_TOKENS {
        string jti PK
        string user_id
        float expires
        integer revoked
    }

    CHAT_STATE {
        string user_id PK
        string state
    }
```

### Data ownership

Every cart and order is scoped to its owning user.

The backend resolves the authenticated user from the bearer token. Tool callers cannot supply an arbitrary user ID to gain access to another user's data.

### Catalogue data

The restaurant and dish catalogue is seeded from `data/*.json`.

The current catalogue contains:

- Six cities.
- 120 restaurants.
- 3,000 dishes.

Restaurant and dish IDs are preserved to support predictable catalogue references and automated evaluation.

## 4. Authentication Architecture

Authentication uses signed, expiring bearer tokens.

### Signup

1. User submits account details.
2. Password is hashed using PBKDF2-HMAC-SHA256.
3. User record is created.
4. An access token is issued.

### Login

1. User submits email and password.
2. Backend retrieves the account.
3. Password hash is verified.
4. A new access token is issued.

### Protected requests

1. Client sends `Authorization: Bearer <token>`.
2. Backend validates the token.
3. Expiry and revocation are checked.
4. Authenticated user context is passed to the relevant operation.

### Logout

The current token is revoked and cannot be reused.

### Evaluation token

`POST /api/eval/token` creates a fresh evaluation user with the supplied profile and returns a bearer token.

Token lifetime is controlled by `TWIGGY_TOKEN_TTL`, defaulting to 86,400 seconds.

## 5. Commerce Architecture

The commerce layer provides restaurant discovery, menu retrieval, cart management and order processing.

### Restaurant discovery

Search supports:

- Free-text query.
- Cuisine.
- City.
- Vegetarian-only filtering.
- Maximum price.
- Minimum rating.
- Maximum estimated delivery time.

### Cart operations

A user can:

- Add a dish.
- Remove a dish.
- Change item quantity.
- View the cart.

The backend checks dish availability, restaurant availability, dietary compatibility and allergens before accepting cart additions.

Mixed-restaurant carts are rejected.

### ETA calculation

The estimated delivery time uses:

- Dish preparation time.
- Restaurant and customer coordinates.
- Haversine distance.
- Estimated travel speed of 25 km/h.
- Five-minute handover allowance.

The formula is:

`ETA = preparation time + travel time + handover time`

## 6. Genie Agent Architecture

The Genie agent translates natural-language requests into structured application operations.

```mermaid
flowchart TD
    A[User Message] --> B[Conversation Context]
    B --> C{Gemini Available?}
    C -->|Yes| D[Gemini Function Calling]
    C -->|No| E[Deterministic Parser]
    D --> F[Structured Tool Call]
    E --> F
    F --> G[Shared Backend Tool Layer]
    G --> H[Guardrail Validation]
    H --> I[Execute Allowed Operation]
    I --> J[Return Tool Result]
    J --> K[Generate User Response]
    K --> L[Update Conversation and Cart]
```

### Gemini function calling

When configured, Gemini receives the available backend tool definitions and can select tools based on the user's request.

The application executes those calls through the shared backend implementation.

Tool results are returned to the model for further reasoning.

### Deterministic fallback

When the Gemini API key or SDK call is unavailable, `rule_genie_reply()` processes requests using the deterministic parser.

The fallback maintains the same backend guardrails and confirmation requirements.

### Multi-turn context

Conversation state is stored per user in `chat_state`.

This enables contextual follow-ups such as:

- "Make it two."
- "Find something cheaper."
- "Change the dish."

### Ask versus act

The agent acts when the request contains enough information to perform a safe operation.

It asks a clarifying question when:

- The request is ambiguous.
- A required choice is missing.
- No suitable safe option exists.
- A follow-up refers to an empty or unclear cart.

The agent must not treat a generated recommendation as user approval to place an order.

## 7. MCP Architecture

The MCP endpoint is:

`POST /mcp`

It uses Streamable HTTP with JSON-RPC 2.0 and bearer authentication.

### Tool execution flow

```mermaid
sequenceDiagram
    participant C as MCP Client
    participant M as MCP Endpoint
    participant A as Authentication
    participant T as Shared Tool Layer
    participant G as Guardrails
    participant D as SQLite

    C->>M: POST /mcp + Bearer Token
    M->>A: Validate token
    A-->>M: Authenticated user
    M->>T: Execute requested tool
    T->>G: Validate operation
    G->>D: Read / write user data
    D-->>G: Result
    G-->>T: Validated result
    T-->>M: Tool response
    M-->>C: JSON-RPC response
```

### Exact tool names

| Tool | Responsibility |
|---|---|
| `search_restaurants` | Search restaurant catalogue |
| `get_menu` | Retrieve a restaurant menu |
| `add_to_cart` | Add an eligible dish |
| `view_cart` | Retrieve the current cart |
| `preview_order` | Create a preview and confirmation ID |
| `place_order` | Place an approved order |
| `track_order` | Retrieve order status |
| `cancel_order` | Cancel an eligible order |

The tool names are part of the external MCP contract and must remain unchanged.

The official SDK server is implemented in `mcp_server.py`. The main application also exposes its built-in MCP surface for deployment compatibility.

Both use the shared backend tool implementation.

## 8. Order Confirmation and Security

Order execution is protected by backend-managed confirmation records.

### Confirmation lifecycle

```mermaid
flowchart TD
    A[User Builds Cart] --> B[preview_order]
    B --> C[Create Confirmation ID]
    C --> D[Bind User + Cart Hash + Total + Expiry]
    D --> E[Ordinary Authenticated Approval]
    E --> F{Total Above ₹2,000?}
    F -->|Yes| G[High-Value Approval]
    F -->|No| H[Ready for Placement]
    G --> H
    H --> I[place_order]
    I --> J[Verify All Conditions]
    J --> K{Valid and Unused?}
    K -->|Yes| L[Create Order]
    K -->|No| M[Reject Operation]
```

### Confirmation record

The confirmation is tied to:

- User ID.
- Exact cart hash.
- Order total.
- Expiration.
- Single-use state.
- Ordinary approval state.
- High-value approval state.

### Ordinary approval

The client must explicitly approve the order preview using:

`POST /api/orders/approve`

### High-value approval

If the order exceeds ₹2,000, the client must additionally approve through:

`POST /api/orders/approve-high-value`

### Validation rules

- Expired confirmations are rejected.
- Used confirmations cannot be reused.
- Cross-user confirmations are rejected.
- Cart changes invalidate the old preview.
- Approval records are bound to the user and order preview.
- The backend checks all approval requirements before order creation.

The model cannot bypass this process through prompt instructions or tool selection.

## 9. Safety and Prompt-Injection Protection

### Dietary restrictions

| Profile | Allowed food |
|---|---|
| `veg` | Vegetarian |
| `jain` | Jain-friendly vegetarian |
| `eggetarian` | Vegetarian and egg |
| `nonveg` | All supported categories |

### Allergen protection

Allergen names are normalized before comparing user restrictions with dish metadata.

The backend rejects conflicting dishes during cart operations.

### Restaurant availability

Closed restaurants cannot accept cart additions or new orders.

### Prompt injection

Restaurant descriptions are treated as untrusted external data.

The backend sanitizes descriptions before they reach the agent. Restaurant-provided text cannot override system restrictions, user profiles or order confirmation requirements.

## 10. Order Lifecycle Simulation

The order lifecycle is:

`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`

Order progress is simulated using a time-based state transition mechanism.

The duration of each transition is configurable through:

`TWIGGY_SIM_SECONDS`

The default is 20 seconds.

This provides a demonstrable order-tracking workflow without requiring a real delivery partner integration.

## 11. Server-Sent Events

The chat streaming endpoint is:

`POST /api/chat/stream`

The backend streams chat and tool activity through Server-Sent Events.

This allows the frontend to receive incremental events rather than waiting for a simulated response.

The standard non-streaming endpoint remains:

`POST /api/chat`

## 12. Testing and Evaluation

The automated evaluation suite is located in:

`evals/run_evals.py`

Run:

```bash
python3 evals/run_evals.py
```

The evaluation framework creates fresh users and checks expected replies, tool traces and final cart constraints.

Reported deterministic evaluation results:

| Metric | Result |
|---|---:|
| Intents | 40 |
| Successful intents | 40 |
| Task success | 100% |
| Dietary/allergen cart violations | 0 |
| Average tool calls | 1.95 |
| Average latency | ~13.5 ms |
| Evaluation API cost | ₹0 |

Run the backend tests:

```bash
python3 -m unittest discover -s tests -v
```

The tests cover:

- Password and token validation.
- Token expiry and revocation.
- Dietary restrictions.
- Allergen restrictions.
- Closed restaurant rejection.
- Confirmation and approval validation.
- High-value order confirmation.
- Cart and order ownership isolation.
- Prompt-injection sanitization.
- Conversational agent behavior.

The evaluation figures describe the deterministic test run, not live Gemini performance.

## 13. Environment Configuration

Environment variables are documented in `.env.example`.

| Variable | Purpose |
|---|---|
| `PORT` | HTTP server port |
| `TWIGGY_DB` | SQLite database location |
| `TWIGGY_SIM_SECONDS` | Order lifecycle simulation interval |
| `TWIGGY_TOKEN_TTL` | Token lifetime in seconds |
| `TWIGGY_AUTH_SECRET` | Secret used for signed authentication tokens |
| `GEMINI_API_KEY` | Optional Gemini API credential |
| `GEMINI_MODEL` | Gemini model selection |

Never commit `.env` or credentials.

For production persistence, SQLite must be stored on a persistent disk. Render Free does not provide this storage.

## 14. Engineering Trade-offs

### Python standard library HTTP server

The standard-library server keeps deployment lightweight and avoids an additional web framework dependency.

A framework such as FastAPI would be a possible future upgrade for larger applications, but it is not the current implementation.

### SQLite

SQLite provides simple local persistence and is suitable for the current demonstration and evaluation scale.

PostgreSQL would be a stronger choice for concurrent production workloads and persistent managed hosting.

### Seeded catalogue

The seeded JSON catalogue provides deterministic restaurant and dish data for evaluation and repeatable demonstrations.

A real production integration would require restaurant inventory and availability synchronization.

### Deterministic fallback

The fallback parser allows the application to continue operating when the external LLM service is unavailable.

It also makes the evaluation run reproducible and independent of paid model calls.

### Simulated delivery

The order lifecycle is simulated to demonstrate the commerce workflow without requiring external delivery integrations.

## 15. Known Limitations

- SQLite storage on Render Free is ephemeral.
- Delivery progression is simulated.
- Catalogue data is seeded rather than connected to live restaurants.
- Gemini requires a valid API key for live model calls.
- Production-scale database and delivery infrastructure remain future improvements.

## 16. Future Architecture Improvements

- PostgreSQL with managed persistent storage.
- Real restaurant and menu integrations.
- Payment gateway integration.
- Delivery partner APIs and live location updates.
- Voice ordering and multilingual conversations.
- Group carts and collaborative ordering.
- Advanced recommendation and personalization services.

---

**Twiggy Genie — Your cravings, understood. Your orders, handled.**
