"""Demo MCP tools: weather, todos."""

import random
from datetime import datetime

# In-memory todo storage
_todos: list[dict] = [
    {"id": 1, "text": "Review MCP OAuth architecture", "done": False},
    {"id": 2, "text": "Deploy container to ACA", "done": True},
]
_next_id = 3


def get_weather(city: str) -> dict:
    """Get current weather for a city (simulated)."""
    conditions = ["Sunny", "Cloudy", "Rainy", "Partly Cloudy", "Windy"]
    return {
        "city": city,
        "temperature_f": random.randint(32, 100),
        "condition": random.choice(conditions),
        "humidity_pct": random.randint(20, 90),
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }


def list_todos() -> list[dict]:
    """List all todo items."""
    return list(_todos)


def add_todo(text: str) -> dict:
    """Add a new todo item. Returns the created item."""
    global _next_id
    item = {"id": _next_id, "text": text, "done": False}
    _todos.append(item)
    _next_id += 1
    return item
