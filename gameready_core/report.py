# GameReady: turns a check's result.json into a report.html that opens in any browser.
import html, json, os

GRADE_COLOURS = {"PASS": "#2e9e5b", "WARN": "#e0a100", "FAIL": "#d23c3c", "INFO": "#5b7bd5", "SKIP": "#8a8a8a", "ERROR": "#d23c3c"}
ARCADE = '<a href="https://arcadeai.io">arcadeai.io</a>'

CSS = """
body{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:0;background:#f4f2ee;color:#222}
header{background:#1d1d24;color:#fff;padding:18px 28px}
header h1{margin:0;font-size:22px} header .sub{opacity:.75;font-size:14px;margin-top:4px}
main{max-width:1100px;margin:0 auto;padding:20px 28px}
.badge{display:inline-block;padding:2px 10px;border-radius:12px;color:#fff;font-weight:600;font-size:13px}
.big{font-size:20px;padding:6px 18px;border-radius:16px}
.card{background:#fff;border-radius:10px;padding:14px 18px;margin:12px 0;box-shadow:0 1px 3px rgba(0,0,0,.08)}
.card h3{margin:0 0 6px;font-size:16px;display:flex;gap:10px;align-items:center}
.card ul{margin:6px 0 0;padding-left:20px;color:#444;font-size:14px}
.fix{background:#fff6dc;border-left:4px solid #e0a100;padding:8px 12px;margin-top:8px;font-size:14px}
table{border-collapse:collapse;width:100%;font-size:14px;background:#fff}
td,th{padding:6px 8px;border-bottom:1px solid #eee;text-align:left}
.imgs{display:flex;gap:10px;flex-wrap:wrap} .imgs img{width:400px;max-width:100%;border-radius:8px;border:1px solid #ddd}
.legend{font-size:13px;color:#555}
footer{text-align:center;color:#777;font-size:13px;padding:24px}
a{color:#3a5bd0}
"""


def badge(g, big=False):
    return '<span class="badge%s" style="background:%s">%s</span>' % (" big" if big else "", GRADE_COLOURS.get(g, "#888"), html.escape(g))


def footer(version):
    return '<footer>GameReady %s &middot; free and open source &middot; made by the team behind %s</footer>' % (html.escape(version), ARCADE)


def write_report(outdir):
    with open(os.path.join(outdir, "result.json"), encoding="utf-8") as f:
        r = json.load(f)
    e = html.escape
    parts = ['<!doctype html><html><head><meta charset="utf-8"><title>GameReady: %s</title><style>%s</style></head><body>' % (e(r["file_name"]), CSS)]
    parts.append('<header><h1>GameReady report: %s</h1><div class="sub">Target: %s &middot; checked with Blender %s</div></header><main>'
                 % (e(r["file_name"]), e(r.get("target_label", r.get("target", ""))), e(r.get("blender", ""))))
    if r.get("error"):
        parts.append('<div class="card"><h3>%s Could not check this model</h3><p>%s</p></div>' % (badge("ERROR"), e(r["error"])))
    else:
        verdict = {"PASS": "Game-ready for this target.", "WARN": "Usable, but worth fixing the warnings.", "FAIL": "Not game-ready yet: fix the failed checks."}.get(r["overall"], "")
        parts.append('<div class="card"><h3>%s %s</h3><div>%s</div></div>' % (badge(r["overall"], True), e(r["file"]), e(verdict)))
        pv = r.get("images", {}).get("preview", [])
        if pv:
            parts.append('<div class="imgs">%s</div>' % "".join('<img src="%s" alt="preview">' % e(p) for p in pv))
        for c in r["checks"]:
            parts.append('<div class="card"><h3>%s %s</h3><div>%s</div>' % (badge(c["grade"]), e(c["title"]), e(c["summary"])))
            if c["details"] and c["id"] != "stretch":
                parts.append("<ul>%s</ul>" % "".join("<li>%s</li>" % e(d) for d in c["details"]))
            if c.get("fix"):
                parts.append('<div class="fix"><b>How to fix:</b> %s</div>' % e(c["fix"]))
            parts.append("</div>")
        anims = r.get("animations", [])
        if anims:
            parts.append('<div class="card"><h3>Animation stretch, per animation</h3><table><tr><th>Animation</th><th>Grade</th><th>Skin stretched</th><th>Worst stretch</th><th>Worst body part</th><th>Length</th></tr>')
            for a in sorted(anims, key=lambda a: -a["stretched_pct"]):
                parts.append("<tr><td>%s</td><td>%s</td><td>%.2f%%</td><td>x%.1f</td><td>%s (frame %s)</td><td>%.2f s</td></tr>"
                             % (e(a["name"]), badge(a["grade"]), a["stretched_pct"], a["max_stretch"], e(str(a["worst_bone"])), e(str(a["worst_frame"])), a["seconds"]))
            parts.append("</table></div>")
        heat = r.get("images", {}).get("heatmaps", [])
        if heat:
            lim = r.get("limits", {})
            parts.append('<div class="card"><h3>Heat maps</h3><div class="legend">Each picture shows the worst frame of an animation. '
                         '<b style="color:#e68a00">Orange</b>: skin stretched past x%g. <b style="color:#d23c3c">Red</b>: past x%g, where tears and slivers show in game.</div>'
                         % (lim.get("heat_orange", 1.3), lim.get("stretch_ratio", 1.6)))
            for h in heat:
                parts.append('<h4>%s %s (frame %s)</h4><div class="imgs">%s</div>' % (badge(h["grade"]), e(h["animation"]), e(str(h["frame"])),
                             "".join('<img src="%s" alt="heat map">' % e(f) for f in h["files"])))
            parts.append("</div>")
        if r.get("render_error"):
            parts.append('<div class="card"><h3>%s Pictures could not be rendered</h3><pre>%s</pre></div>' % (badge("INFO"), e(r["render_error"])))
    parts.append("</main>" + footer(r.get("gameready", "")) + "</body></html>")
    path = os.path.join(outdir, "report.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(parts))
    return path, r


def write_index(root, rows, version, target_label):
    e = html.escape
    parts = ['<!doctype html><html><head><meta charset="utf-8"><title>GameReady summary</title><style>%s</style></head><body>' % CSS,
             '<header><h1>GameReady summary</h1><div class="sub">%d models &middot; target: %s</div></header><main><table>' % (len(rows), e(target_label)),
             "<tr><th>Model</th><th>Result</th><th>Problems</th></tr>"]
    for rel, r in rows:
        probs = "; ".join("%s: %s" % (c["title"], c["summary"]) for c in r.get("checks", []) if c["grade"] in ("WARN", "FAIL")) or (r.get("error") or "none")
        parts.append('<tr><td><a href="%s">%s</a></td><td>%s</td><td>%s</td></tr>' % (e(rel), e(r["file_name"]), badge(r.get("overall", "ERROR")), e(probs)))
    parts.append("</table></main>" + footer(version) + "</body></html>")
    path = os.path.join(root, "index.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(parts))
    return path
