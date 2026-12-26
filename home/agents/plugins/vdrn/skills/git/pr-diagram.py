"""PR module diagram: read a PR diagram JSON object and emit standalone SVG."""
import json
import sys
import unicodedata
from html import escape


def render(spec):
    modules = spec["modules"]
    def valid_line(value):
        return isinstance(value, str) and value.isprintable() and bool(value.strip())

    if not valid_line(spec["title"]):
        raise ValueError("expected a single-line title")
    if not isinstance(modules, dict) or not modules:
        raise ValueError("expected at least one module")
    for name, body in modules.items():
        if not valid_line(name) or not isinstance(body, list) or not all(map(valid_line, body)):
            raise ValueError("expected module names and arrays of single-line labels")
    calls = spec["calls"]
    if not isinstance(calls, list):
        raise ValueError("expected an array of calls")
    incoming = {name: [] for name in modules}
    outgoing = {name: [] for name in modules}
    for i, (source, mode, target) in enumerate(calls):
        if mode not in ("wait", "dispatch") or source not in modules or target not in modules:
            raise ValueError("unknown module or call mode")
        incoming[target].append(i)
        outgoing[source].append(i)

    # Longest path sets the row. Input order breaks ties within a row.
    rank = {}
    while len(rank) < len(modules):
        before = len(rank)
        for name in modules.keys() - rank.keys():
            parents = [calls[i][0] for i in incoming[name]]
            if all(p in rank for p in parents):
                rank[name] = max((rank[p] + 1 for p in parents), default=0)
        if len(rank) == before:
            raise ValueError("expected an acyclic call graph")
    rows = [[] for _ in range(max(rank.values()) + 1)]
    for name in modules:
        rows[rank[name]].append(name)

    longest = max(sum(2 if unicodedata.east_asian_width(c) in "FW" else 1 for c in text)
                  for name, body in modules.items() for text in [name, *body])
    w = max(258, 28 + 9 * longest)
    h = max(100, 26 + 21 * max(map(len, modules.values())))
    gap = max(56, 12 * max(1, len(calls)) + 8)
    pos = {name: (24 + col * (w + 62), 16 + row * (h + gap))
           for row, names in enumerate(rows) for col, name in enumerate(names)}
    right = max(x for x, y in pos.values()) + w
    # Give each bypass its own bottom port between the center and right edge.
    # The middle of that interval stays the preferred port for a lone bypass.
    bypass_ports = {}
    for source, edges in outgoing.items():
        bypasses = [i for i in edges if rank[calls[i][2]] > rank[source] + 1]
        for slot, i in enumerate(bypasses, 1):
            bypass_ports[i] = pos[source][0] + w / 2 + (w / 2) * slot / (len(bypasses) + 1)
    gutter = right
    routes = []
    side_ports = set()
    for target, edges in incoming.items():
        x, y = pos[target]
        ordered = sorted(edges, key=lambda i: (right + w if rank[target] > rank[calls[i][0]] + 1 else pos[calls[i][0]][0]))
        tied = len(edges) > 1 and len({calls[i][1] for i in edges}) == 1
        spacing = 8 if tied else 20
        first = x + w / 2 - spacing * (len(edges) - 1) / 2
        aligned = [i for i in ordered if pos[calls[i][0]][0] == x and rank[target] == rank[calls[i][0]] + 1]
        if len(aligned) == 1:
            first = x + w / 2 - spacing * ordered.index(aligned[0])
        for n, i in enumerate(ordered):
            source, mode, _ = calls[i]
            sx, sy = pos[source]
            port = first + n * spacing
            start = sx + w / 2
            if rank[target] > rank[source] + 1:
                start = bypass_ports[i]
            elif len(outgoing[source]) > 1 and sx != x:
                start += (1 if x > sx else -1) * w / 4
            bottom = sy + h
            track = bottom + 16 + 6 * i
            if rank[target] > rank[source] + 1:
                gutter = max(right + 24, gutter + 12)
                approach = y - 24 - 4 * i
                # A right-edge port can reach the gutter directly when it
                # faces open space. Keep the row-gap route behind a neighbor.
                if rows[rank[source]][-1] == source and source not in side_ports:
                    exit_y = sy + h / 2
                    points = [(sx + w, exit_y), (gutter, exit_y)]
                    side_ports.add(source)
                else:
                    points = [(start, bottom), (start, track), (gutter, track)]
                if rows[rank[target]][-1] == target and target not in side_ports:
                    entry_y = y + h / 2
                    points.extend([(gutter, entry_y), (x + w, entry_y)])
                    side_ports.add(target)
                else:
                    points.extend([(gutter, approach), (port, approach), (port, y)])
            else:
                points = [(start,bottom),(start,track),(port,track),(port,y)]
            routes.append((mode, points))
    width = gutter + 24
    height = max(y for x,y in pos.values()) + h + 16
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title">',
             f'<title id="title">{escape(spec["title"])}</title>',
             '<style>.add{fill:oklch(46% .12 145)}.remove{fill:oklch(48% .16 25)}</style>',
             '<defs><marker id="arrow" viewBox="0 0 8 8" markerWidth="6" markerHeight="6" refX="8" refY="4" orient="auto"><path d="M0 0L8 4L0 8Z"/></marker></defs>',
             '<rect width="100%" height="100%" fill="white"/>']
    for mode, points in routes:
        coords = ' '.join(f'{x:g},{y:g}' for x, y in points)
        dash = ' stroke-dasharray="5"' if mode == "dispatch" else ''
        parts.append(f'<polyline points="{coords}" fill="none" stroke="black" stroke-width="1.7"{dash} marker-end="url(#arrow)"/>')
    for name, (x,y) in pos.items():
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5" fill="white" stroke="black"/>')
        for i, text in enumerate([name,*modules[name]]):
            style = 'font-weight="700"' if not i else ''
            if i and text.startswith('+ '):
                style = 'class="add" fill="#226929"'
            elif i and text.startswith('- '):
                style = 'class="remove" fill="#a5292b"'
            parts.append(f'<text x="{x+12}" y="{y+21+21*i}" font-family="MonoLisaCode, MonoLisaText, ui-monospace, monospace" font-size="13" {style}>{escape(text)}</text>')
    return '\n'.join([*parts,'</svg>'])


if __name__ == "__main__":
    try:
        print(render(json.load(sys.stdin)))
    except (ValueError, KeyError, TypeError) as exc:
        sys.exit(f"direct SVG: {exc}")
