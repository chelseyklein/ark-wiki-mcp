import requests
from bs4 import BeautifulSoup, NavigableString
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("ark-wiki")

BASE = "https://ark.wiki.gg"
API_URL = f"{BASE}/api.php"
HEADERS = {"User-Agent": "ark-wiki-mcp/0.1 (personal Claude Code MCP tool)"}


def _api_get(params: dict) -> dict:
    resp = requests.get(API_URL, params={**params, "format": "json"}, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    return resp.json()


def _wiki_url(title: str) -> str:
    return f"{BASE}/wiki/{title.replace(' ', '_')}"


def _opensearch(query: str, limit: int = 5) -> list:
    data = _api_get({"action": "opensearch", "search": query, "limit": limit})
    return data[1] if isinstance(data, list) and len(data) > 1 else []


def _resolve_title(title: str) -> str | None:
    data = _api_get({"action": "query", "titles": title, "redirects": 1})
    for page_id, page in data.get("query", {}).get("pages", {}).items():
        if page_id != "-1" and "missing" not in page:
            return page["title"]
    return None


def _cargo_query(table: str, where: str, fields: str, limit: int = 10) -> list:
    data = _api_get({"action": "cargoquery", "tables": table, "where": where, "fields": fields, "limit": limit})
    return [row["title"] for row in data.get("cargoquery", [])]


def _get_sections(title: str) -> list:
    data = _api_get({"action": "parse", "page": title, "prop": "sections"})
    return data.get("parse", {}).get("sections", [])


def _get_section_html(title: str, index: str) -> str:
    data = _api_get({"action": "parse", "page": title, "prop": "text", "section": index})
    return data.get("parse", {}).get("text", {}).get("*", "")


def _cell_text(cell) -> str:
    """Text of a table cell, falling back to an icon's alt text (ARK wiki tables are often icon-only)."""
    text = cell.get_text(" ", strip=True)
    if text:
        return text
    img = cell.find("img")
    if img and img.get("alt"):
        return img["alt"].rsplit(".", 1)[0].replace("_", " ")
    link = cell.find("a")
    if link and link.get("title"):
        return link["title"]
    return ""


def _header_legend(header_cells) -> list:
    """Expand <th colspan> into column labels. ARK wiki tables commonly merge an icon+name
    header over both the item-name and quantity columns, so special-case that shape."""
    legend = []
    for c in header_cells:
        span = int(c.get("colspan", "1") or "1")
        label = _cell_text(c)
        if span == 2 and c.find("img"):
            legend += ["Item", "Quantity"]
        else:
            legend += [label or "?"] * span
    return legend


def _table_to_text(table) -> str:
    trs = table.find_all("tr")
    if not trs:
        return ""
    header_cells = trs[0].find_all("th")
    legend = _header_legend(header_cells) if header_cells else []
    data_trs = trs[1:] if header_cells else trs

    lines = []
    for tr in data_trs:
        values = [_cell_text(c) for c in tr.find_all(["td", "th"])]
        line = " | ".join(v for v in values if v)
        if line:
            lines.append(line)

    caption = table.get("data-description", "")
    header_bits = [b for b in (f"[{caption}]" if caption else "", f"Columns: {' | '.join(legend)}" if legend else "")]
    header_line = " ".join(b for b in header_bits if b)
    return (header_line + "\n" if header_line else "") + "\n".join(lines)


def _select_preferred_tabber_panels(soup) -> None:
    """ARK wiki pages often tab data by game version (ASE vs ASA). Keep only the ASA tab when both exist."""
    for tabber in soup.find_all("div", class_="tabber"):
        tabs = tabber.select(".tabber__tab")
        panels = tabber.select(".tabber__panel")
        if len(panels) <= 1:
            continue
        preferred = next((i for i, t in enumerate(tabs) if "ascended" in t.get_text(strip=True).lower()), 0)
        for i, panel in enumerate(panels):
            if i != preferred:
                panel.decompose()


def _tables_to_text_inplace(soup) -> None:
    while True:
        tables = soup.find_all("table")
        leaf_tables = [t for t in tables if not t.find("table")]
        if not leaf_tables:
            break
        for t in leaf_tables:
            t.replace_with(NavigableString("\n" + _table_to_text(t) + "\n"))


def _html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.select("sup, .mw-editsection, script, style"):
        tag.decompose()
    _select_preferred_tabber_panels(soup)
    _tables_to_text_inplace(soup)
    root = soup.find("div", class_="mw-parser-output") or soup
    lines = [ln.strip() for ln in root.get_text("\n", strip=True).split("\n")]
    return "\n".join(ln for ln in lines if ln)


@mcp.tool()
def search_wiki(query: str, limit: int = 5) -> list:
    """Search the ARK Official Community Wiki (ark.wiki.gg) for page titles matching a name or keyword.
    Use this first if you're unsure of the exact creature/item name or spelling."""
    return _opensearch(query, limit)


@mcp.tool()
def get_creature_info(name: str) -> dict:
    """Get structured facts about an ARK creature: diet, temperament, threat level, whether it's
    tameable/breedable/rideable, movement type, which maps it spawns on, saddle + saddle level,
    drag weight, XP values, and base stats (health/stamina/oxygen/food/weight/melee/speed) per variant.
    Accepts approximate names, e.g. 'rex', 'rock drake', 'giga'."""
    resolved = _resolve_title(name)
    if not resolved:
        return {"error": f"No wiki page found for '{name}'", "suggestions": _opensearch(name)}

    fields = ("Name,Diet,Temperament,ThreatLevel,Tameable,Breedable,Rideable,Aerial,Aquatic,"
              "Terrestrial,WildMaps,Saddle,SaddleLevel,DragWeight,KillExperience,Basexp")
    creature_rows = _cargo_query("Creatures", f'Name="{resolved}"', fields)
    if not creature_rows:
        return {"error": f"'{resolved}' has no creature data on record (may not be a creature page)",
                "wiki_url": _wiki_url(resolved)}

    info = creature_rows[0]
    wild_maps = info.pop("WildMaps", "")
    info["wild_maps"] = wild_maps.split(",") if wild_maps else []

    stats_fields = "variant,health1,stamina1,oxygen1,food1,weight1,damage1,speed1,torpor1"
    info["base_stats_by_variant"] = _cargo_query("CreatureStats", f'_pageName="{resolved}"', stats_fields)
    info["wiki_url"] = _wiki_url(resolved)
    return info


@mcp.tool()
def get_crafting_recipe(item: str) -> dict:
    """Get the crafting recipe for an ARK item or structure: ingredients with quantities, crafting
    station(s), required character level, engram points cost, crafting time, and engram prerequisites.
    Accepts approximate names, e.g. 'fabricator', 'tek rifle'."""
    resolved = _resolve_title(item)
    if not resolved:
        return {"error": f"No wiki page found for '{item}'", "suggestions": _opensearch(item)}

    fields = ("requiredLevel,engramPoints,craftingTime,craftedIn,craftedIn2,craftedIn3,"
              "prerequisite1,prerequisite2,prerequisite3,"
              + ",".join(f"ingredient{i},quantity{i}" for i in range(1, 16)))
    rows = _cargo_query("Craftables", f'_pageName="{resolved}"', fields)
    if not rows:
        return {"error": f"'{resolved}' has no crafting recipe on record (may not be craftable)",
                "wiki_url": _wiki_url(resolved)}

    row = rows[0]
    ingredients = []
    for i in range(1, 16):
        ing = row.get(f"ingredient{i}", "")
        qty = row.get(f"quantity{i}", "")
        if ing:
            ingredients.append({"item": ing, "quantity": qty})

    stations = [row.get(k, "") for k in ("craftedIn", "craftedIn2", "craftedIn3")]
    prereqs = [row.get(k, "") for k in ("prerequisite1", "prerequisite2", "prerequisite3")]

    return {
        "item": resolved,
        "required_level": row.get("requiredLevel"),
        "engram_points": row.get("engramPoints"),
        "crafting_time_seconds": row.get("craftingTime"),
        "crafted_in": [s for s in stations if s],
        "ingredients": ingredients,
        "engram_prerequisites": [p for p in prereqs if p],
        "wiki_url": _wiki_url(resolved),
    }


@mcp.tool()
def list_wiki_sections(title: str) -> dict:
    """List the section headings available on an ARK wiki page (e.g. 'Taming', 'Taming Food',
    'KO Strategy', 'Drops', 'Breeding', 'Combat'). Use this to discover what's on a page, then
    call get_wiki_section for the one you actually need."""
    resolved = _resolve_title(title)
    if not resolved:
        return {"error": f"No wiki page found for '{title}'", "suggestions": _opensearch(title)}
    sections = _get_sections(resolved)
    return {"page": resolved, "sections": [s["line"] for s in sections]}


@mcp.tool()
def get_wiki_section(title: str, section: str) -> str:
    """Get the text content of one section of an ARK wiki page. Best for prose-heavy info not covered
    by the structured tools: exact taming food amounts and narcotic counts (section='Taming Food' or
    'KO Strategy'), spawn locations/habitat, drops, combat strategy, breeding notes, etc. Section name
    is matched loosely (case-insensitive, substring ok), e.g. section='taming food'."""
    resolved = _resolve_title(title)
    if not resolved:
        return f"No wiki page found for '{title}'. Try: {', '.join(_opensearch(title))}"

    sections = _get_sections(resolved)
    section_lower = section.strip().lower()
    match = next((s for s in sections if s["line"].strip().lower() == section_lower), None)
    if not match:
        match = next((s for s in sections if section_lower in s["line"].strip().lower()), None)
    if not match:
        available = ", ".join(s["line"] for s in sections)
        return f"No section matching '{section}' on page '{resolved}'. Available sections: {available}"

    html = _get_section_html(resolved, match["index"])
    text = _html_to_text(html)
    return f"# {resolved} — {match['line']}\n\n{text}"


if __name__ == "__main__":
    mcp.run()
