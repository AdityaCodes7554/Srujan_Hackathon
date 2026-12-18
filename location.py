"""Step 1: turn a user-typed place name into coordinates (Open-Meteo geocoding)."""
import requests

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"


def search_locations(query: str, max_results: int = 5) -> list[dict]:
    """Return matching places as dicts: name, region, country, latitude, longitude.

    Returns an empty list if nothing matches. Raises RuntimeError on network/API failure.
    """
    query = query.strip()
    if len(query) < 2:
        return []
    try:
        resp = requests.get(
            GEOCODING_URL,
            params={"name": query, "count": max_results, "language": "en", "format": "json"},
            timeout=10,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f"Could not reach the location service: {exc}") from exc

    results = resp.json().get("results", [])
    return [
        {
            "name": r.get("name", ""),
            "region": r.get("admin1", ""),
            "country": r.get("country", ""),
            "latitude": r["latitude"],
            "longitude": r["longitude"],
        }
        for r in results
    ]


def label(place: dict) -> str:
    """Human-readable label, e.g. 'Pune, Maharashtra, India'."""
    parts = [place["name"], place["region"], place["country"]]
    return ", ".join(p for p in parts if p)
