"""Rebuild the script-free demo from the SQLite fixture and experiment reports."""
from contextlib import closing
from html import escape
import json

import lab


def snapshot():
    blocks = []
    phases = [
        ("08:59:59", "The grant has not started", "Staff access covers the bulletin. Neither incident notes nor legal drafts may enter this request."),
        ("09:00:00", "The grant takes effect", "The start time is inclusive. The temporary grant adds one document to the pool before ranking."),
        ("09:59:59", "One second left", "The response notes are still eligible. Select 10:00:00 to see what remains after the server rechecks access."),
        ("10:00:00", "The grant has expired", "The upper bound is exclusive. The next search removes the incident notes from both the answer and its citations. The staff bulletin remains."),
    ]
    with closing(lab.database()) as db:
        for key, (clock, title, reason) in zip("abcd", phases, strict=True):
            result = lab.search(db, "alex", lab.utc(clock), "orion outage update")
            hits = result["results"]
            evidence = db.execute("SELECT doc_id,basis FROM audit_hits WHERE request_id=? ORDER BY position",
                                  (result["request_id"],))
            basis = " &nbsp; · &nbsp; ".join(f'{r[0]} / {r[1]}' for r in evidence)
            cards = "".join(
                f'<div class="hit"><span class="pill">{hit["citation"]}</span>'
                f'<b>{escape(hit["title"])}</b><p>{escape(hit["excerpt"])}</p></div>' for hit in hits
            )
            blocks.append(f"""<div class="box frame {key}">
<article><div class="eyebrow">Employee view · {clock}</div><h2>Returned sources ({len(hits)})</h2>{cards}</article>
<aside><div class="eyebrow">Analyst view · Request #{result['request_id']}</div><h2>{title}</h2>
<p>{reason}</p><div class="proof"><b>Why access was allowed</b><code>{basis}</code></div></aside></div>""")

    def report(name):
        return json.loads((lab.ROOT / "reports" / (name + ".json")).read_text("utf-8"))

    retrieval, detection = report("retrieval"), report("detection")
    bars = []
    for name, row in zip(["Keywords · filter after", "Keywords · filter first", "Aliases + TF-IDF · filter first"],
                         [retrieval["methods"][k] for k in ("keyword_post", "keyword_pre", "vector_pre")], strict=True):
        score = row["recall_at_2"]
        bars.append(f'<div class="meter">{name}<span class="num">{score:.1%}</span>'
                    f'<meter aria-label="{name}" max="1" value="{score}">{score:.1%}</meter></div>')
    rows = "".join(f'<tr><td>{m["name"]}</td><td>{m["tp"]}</td><td>{m["fp"]}</td><td>{m["f1"]:.3f}</td></tr>'
                   for m in detection["models"])
    blocks.append(f"""<div class="grid">
<section class="box panel"><div class="eyebrow">Retrieval · {retrieval['requests']} requests</div><h2>Recall@2 on {retrieval['answerable']} answerable requests</h2>
{''.join(bars)}
<p>Both keyword methods returned zero unauthorized hits. Filtering first preserves eligible matches that would fall below the global cutoff.</p>
<p>Aliases alone matched the TF-IDF score. All methods correctly returned nothing on 10 of 12 empty cases.</p></section>
<section class="box panel"><div class="eyebrow">Offline detection · {detection['test_windows']:,} held-out hours</div>
<h2>Which alerts need review?</h2><table><thead><tr><th>Method</th><th>TP</th><th>FP</th><th>F1</th></tr></thead><tbody>{rows}</tbody></table>
<p>TP counts detected anomalies out of {detection['test_positives']}. FP counts false alarms. Quarterly reviews explain 27 of the 44 false alarms from gradient boosting.</p></section></div>""")
    return "\n".join(blocks)


def render(text):
    start, end = "<!-- BEGIN MEASURED OUTPUT -->", "<!-- END MEASURED OUTPUT -->"
    prefix, old = text.split(start)
    _, suffix = old.split(end)
    return prefix + start + "\n" + snapshot() + "\n" + end + suffix


if __name__ == "__main__":
    path = lab.ROOT / "replay.html"
    path.write_text(render(path.read_text("utf-8")), encoding="utf-8")
