# 🧞 Twiggy Genie
### An AI-Powered Food Ordering Agent | Multi-City Commerce | Model Context Protocol

<p align="center">
  <strong>Don't browse menus. Just tell Genie what you're craving.</strong>
</p>

<p align="center">
  <a href="https://twiggy-genie-6m5t.onrender.com/">Live Application</a> ·
  <a href="https://github.com/ishaankonathala/twiggy-genie">GitHub Repository</a>
</p>

---

## Overview

**Twiggy Genie** is an AI-powered food ordering platform that transforms natural-language conversations into personalized food orders.

Instead of navigating through multiple restaurant menus, users can simply tell Genie what they want. It understands food preferences, dietary restrictions, allergies, budgets and conversational context to help users discover restaurants, build carts, preview orders and track deliveries.

The platform combines a conversational AI agent, a commerce backend and an authenticated **Model Context Protocol (MCP)** interface to make food ordering accessible to both human users and external AI clients.

It is designed around one principle:

**AI should not just recommend what to order. It should safely execute the entire ordering workflow, with the user's permission.**

## Live Demo

<badge>Live application</badge>

**[Open Twiggy Genie](https://twiggy-genie-6m5t.onrender.com/)**

Health endpoint:

`https://twiggy-genie-6m5t.onrender.com/health`

The application is deployed as a single Python web service with its frontend and backend served together.

## Key Features

### 1. Conversational AI Food Ordering

- Understands natural-language food requests.
- Supports multi-turn conversations and contextual follow-ups.
- Handles requests such as "make it two", "replace the paneer dish" and "find something cheaper".
- Uses Gemini function calling when configured.
- Includes a deterministic fallback when the Gemini API is unavailable.
- Displays tool-call activity and cart information in the interface.

### 2. Personalized Food Discovery

Every user has an individual profile containing:

- City and delivery address.
- Dietary preference: Vegetarian, Jain, Eggetarian or Non-Vegetarian.
- Food allergies and allergens to avoid.
- Default spending budget.

Restaurant discovery supports filtering by cuisine, dietary preference, price and rating.

### 3. Multi-City Commerce

Twiggy Genie supports six cities through a shared commerce backend.

- City-specific restaurant discovery.
- Restaurant menus and dish availability.
- User-specific carts and orders.
- Restaurant availability checks.
- Preparation-time and distance-based delivery ETA estimation.

The seeded catalogue contains:

| Data | Quantity |
|---|---:|
| Cities | 6 |
| Restaurants | 120 |
| Dishes | 3,000 |
| Sample evaluation intents | 40 |

### 4. Complete Ordering Lifecycle

Orders follow a structured lifecycle:

`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`

Users can:

- Add and remove dishes.
- Modify quantities.
- Preview cart totals.
- Confirm orders.
- Track order progress.
- Cancel eligible orders.

Closed restaurants cannot accept new orders.

### 5. Model Context Protocol (MCP)

Twiggy Genie exposes its commerce capabilities through an authenticated **Streamable HTTP MCP endpoint**.

**Endpoint:** `/mcp`

The MCP interface uses JSON-RPC 2.0 and bearer-token authentication.

It exposes eight typed tools:

| Tool | Purpose |
|---|---|
| `search_restaurants` | Discover restaurants using filters |
| `get_menu` | Retrieve restaurant menus |
| `add_to_cart` | Add eligible dishes to a user's cart |
| `view_cart` | Inspect the current cart |
| `preview_order` | Generate an order preview and confirmation ID |
| `place_order` | Place an approved order |
| `track_order` | Retrieve order progress |
| `cancel_order` | Cancel an eligible order |

The MCP interface allows compatible external AI clients, including Claude Desktop, Cursor and MCP Inspector, to interact with the food ordering system.

### 6. Security and AI Guardrails

Safety checks are implemented in the backend rather than relying exclusively on instructions given to the AI model.

**Dietary and allergen protection**
- Rejects dishes that conflict with the user's dietary profile.
- Blocks dishes containing declared allergens.
- Applies checks to every caller, including direct MCP clients.

**Order confirmation**
- Order previews generate unique confirmation IDs.
- Placing an order requires a separate authenticated approval.
- Approvals are tied to the user, cart contents and expiry.
- Changing the cart invalidates the previous preview.
- Confirmation IDs cannot be reused.

**High-value order protection**
- Orders exceeding ₹2,000 require an additional explicit approval.
- The additional approval is independent of the user's default profile budget.

**Restaurant prompt-injection protection**
- Restaurant descriptions are treated as untrusted data.
- Injected instructions are stripped server-side before reaching the agent.
- Restaurant-provided content cannot override system-level ordering restrictions.

**Authentication**
- Signed, expiring bearer tokens.
- Configurable token lifetime.
- Token revocation through logout.
- User-specific profiles, carts and orders.

## Architecture

```text
                USER / EXTERNAL AI CLIENT
                           |
             +-------------+-------------+
             |                           |
       Web Application               MCP Client
             |                           |
             |                    Streamable HTTP
             |                         /mcp
             |                           |
             +-------------+-------------+
                           |
                  PYTHON APPLICATION
                           |
        +------------------+------------------+
        |                  |                  |
   Auth & Profile     Commerce API       Genie Agent
        |                  |                  |
        |                  |          Gemini Function
        |                  |             Calling
        |                  |                  |
        |                  |          Deterministic
        |                  |             Fallback
        |                  |                  |
        +------------------+------------------+
                           |
                    Guardrail Layer
                           |
          +----------------+----------------+
          |                |                |
       Diet &           Budget &         Order
      Allergens         Approval       Validation
                           |
                        SQLite
                           |
                 Restaurants, Menus,
                  Carts and Orders
```

The application uses a single Python server to serve the web interface, commerce REST endpoints and the MCP HTTP surface.

Server-Sent Events (SSE) are also used for streaming chat responses.

## Technology Stack

| Layer | Technologies |
|---|---|
| Backend | Python 3.12, Python standard library HTTP server |
| Database | SQLite |
| Frontend | HTML, CSS, JavaScript |
| AI | Google Gemini, `google-genai` |
| AI Integration | Function calling, deterministic fallback |
| Agent Connectivity | Model Context Protocol |
| MCP SDK | Official Python `mcp` SDK |
| Communication | REST, JSON-RPC 2.0, Streamable HTTP, SSE |
| Testing | Python unittest |
| Evaluation | Custom intent-based evaluation framework |
| Deployment | Docker, Render |

## API Overview

### Authentication and Profile

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/signup` | Register a user |
| POST | `/api/login` | Authenticate a user |
| POST | `/api/logout` | Revoke the current token |
| POST | `/api/profile` | Update user preferences |
| POST | `/api/eval/token` | Generate an evaluation user and token |

### Commerce and Orders

The REST API provides operations for restaurant discovery, menus, cart management, order previews, approvals, order placement and tracking.

Important approval endpoints:

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/orders/approve` | Approve a specific order preview |
| POST | `/api/orders/approve-high-value` | Approve orders exceeding ₹2,000 |

### Health Check

`GET /health`

Returns service health and seeded catalogue counts.

## MCP Integration

Twiggy Genie is designed to work with external MCP-compatible clients.

### Generate a test token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{
    "diet": "veg",
    "allergens": ["peanut"],
    "city": "Bengaluru",
    "budget": 500
  }'
```

The endpoint creates a fresh user with the supplied profile and returns a bearer token.

Use that token in the MCP client's Authorization header.

### Claude Desktop / Cursor configuration

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://YOUR-DEPLOYMENT/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_TOKEN"
      }
    }
  }
}
```

Replace the deployment URL and token with your actual values.

### MCP protocol support

The main application implements the Streamable HTTP MCP surface and supports:

- `initialize`
- `notifications/initialized`
- `tools/list`
- `tools/call`
- `ping`

An additional official SDK implementation is available in `mcp_server.py`.

## Evaluation and Testing

Twiggy Genie includes an automated evaluation framework that runs sample food-ordering intents against the application.

Run the evaluation suite:

```bash
python3 evals/run_evals.py
```

The evaluation framework checks task completion, tool traces and final cart constraints.

### Reported Evaluation Results

| Metric | Result |
|---|---:|
| Intents executed | 40 |
| Successful intents | 40/40 |
| Task success rate | 100% |
| Dietary/allergen violations | 0 |
| Average tool calls per intent | 1.95 |
| Average latency | ~13.5 ms |
| Evaluation API cost | ₹0 |

The reported evaluation run uses the deterministic parser and does not make paid LLM API calls.

Machine-readable results:

`evals/results.json`

Generate the latest JSON report:

```bash
python3 evals/run_evals.py --json
```

Run backend tests:

```bash
python3 -m unittest discover -s tests -v
```

## Local Setup

### Prerequisites

- Python 3.12+
- Git
- pip

### 1. Clone the repository

```bash
git clone https://github.com/ishaankonathala/twiggy-genie.git
cd twiggy-genie
```

### 2. Create a virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
python3 -m pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file using `.env.example` as a reference.

```env
PORT=8000
TWIGGY_DB=twiggy.db
TWIGGY_SIM_SECONDS=20
TWIGGY_TOKEN_TTL=86400
TWIGGY_AUTH_SECRET=your-secure-random-secret

GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-2.0-flash
```

Keep credentials private. Never commit `.env` to GitHub.

Gemini configuration is optional. If the API key or SDK call is unavailable, Genie can use its deterministic fallback.

### 5. Start the application

```bash
python3 app.py
```

Open:

`http://localhost:8000`

### 6. Run tests and evaluations

```bash
python3 -m unittest discover -s tests -v
python3 evals/run_evals.py
```

## Deployment

The repository includes:

- `Dockerfile`
- `render.yaml`
- `Procfile`

The application is deployed on Render as a Python web service.

**Live deployment:**  
https://twiggy-genie-6m5t.onrender.com/

The service reads the port from the `PORT` environment variable.

For persistent SQLite data in production, configure a persistent disk and set `TWIGGY_DB` to a database path on that disk. Render's free service does not provide persistent disk storage, so local database data may be lost after restarts or instance replacement.

Keep `TWIGGY_AUTH_SECRET` stable across deployments to preserve the validity of existing signed tokens.

## Project Structure

```text
twiggy-genie/
│
├── app.py
│   └── Main application, REST API, MCP surface and Genie agent
│
├── mcp_server.py
│   └── Official MCP Python SDK implementation
│
├── static/
│   └── index.html
│       └── Web interface, chat, tool trace and live cart
│
├── data/
│   └── Seeded restaurant and menu catalogue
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
├── ARCHITECTURE.md
└── README.md
```

## Engineering Highlights

Twiggy Genie explores several important areas of modern AI application engineering:

- Building conversational agents that can execute real application workflows.
- Connecting AI agents to external systems through MCP.
- Designing secure, authenticated tool interfaces.
- Separating model reasoning from backend authorization.
- Implementing deterministic fallbacks for AI service availability.
- Protecting user-specific data and enforcing dietary constraints.
- Measuring agent reliability through automated evaluations.
- Combining conversational interfaces with traditional commerce APIs.

## Future Improvements

- Persistent production database and scalable storage.
- Real restaurant and delivery partner integrations.
- Live geolocation-based delivery tracking.
- Voice-based food ordering.
- Group ordering and shared carts.
- Multilingual and Hinglish conversations.
- More advanced recommendation and personalization models.

---

## Author

**Ishaan Konathala**

AI/ML Engineering | Agentic AI | Backend Development | MCP Integrations

**GitHub:** [ishaankonathala](https://github.com/ishaankonathala)

---

<p align="center">
  <strong>Twiggy Genie — Your cravings, understood. Your orders, handled.</strong>
</p>
