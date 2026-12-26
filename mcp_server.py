"""Official MCP Python SDK server for Twiggy Genie.

Run with: python3 mcp_server.py
Streamable HTTP endpoint: http://localhost:8001/mcp
Bearer auth: Authorization: Bearer <token from /api/eval/token>
"""
import os

from mcp.server.fastmcp import FastMCP, Context

import app

mcp = FastMCP(
    "twiggy-genie",
    instructions="Authenticated food-ordering tools for Twiggy Genie.",
    streamable_http_path="/mcp",
    port=int(os.environ.get("MCP_PORT", "8001")),
)


def authenticated_user(ctx: Context):
    request = getattr(ctx.request_context, "request", None)
    auth = request.headers.get("authorization", "") if request else ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    user = app.get_user_by_token(token)
    if not user:
        raise ValueError("Bearer token required")
    return user


@mcp.tool()
def search_restaurants(ctx: Context, query: str = "", cuisine: str = "",
                       city: str = "", veg_only: bool = False,
                       max_price: int | None = None, min_rating: float | None = None,
                       max_eta_minutes: int | None = None, open_only: bool = True,
                       limit: int = 10) -> dict:
    user = authenticated_user(ctx)
    return app.call_tool(user, "search_restaurants", {
        "query": query, "cuisine": cuisine or None, "city": city or None,
        "veg_only": veg_only, "max_price": max_price, "min_rating": min_rating,
        "max_eta_minutes": max_eta_minutes, "open_only": open_only, "limit": limit})


@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str, veg_only: bool = False,
             max_price: int | None = None, max_spice: int | None = None,
             min_spice: int | None = None) -> dict:
    user = authenticated_user(ctx)
    return app.call_tool(user, "get_menu", {"restaurant_id": restaurant_id,
        "veg_only": veg_only, "max_price": max_price, "max_spice": max_spice,
        "min_spice": min_spice})


@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, qty: int = 1) -> dict:
    user = authenticated_user(ctx)
    return app.call_tool(user, "add_to_cart", {"dish_id": dish_id, "qty": qty})


@mcp.tool()
def view_cart(ctx: Context) -> dict:
    user = authenticated_user(ctx)
    return app.call_tool(user, "view_cart", {})


@mcp.tool()
def preview_order(ctx: Context) -> dict:
    user = authenticated_user(ctx)
    return app.call_tool(user, "preview_order", {})


@mcp.tool()
def place_order(ctx: Context, confirmation_id: str) -> dict:
    user = authenticated_user(ctx)
    return app.call_tool(user, "place_order", {"confirmation_id": confirmation_id})


@mcp.tool()
def track_order(ctx: Context, order_id: str) -> dict:
    user = authenticated_user(ctx)
    return app.call_tool(user, "track_order", {"order_id": order_id})


@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> dict:
    user = authenticated_user(ctx)
    return app.call_tool(user, "cancel_order", {"order_id": order_id})


if __name__ == "__main__":
    app.init_db()
    mcp.run(transport="streamable-http")
