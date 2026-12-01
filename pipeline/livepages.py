"""The शब्दकोश pages whose figures the daily job keeps up to date (see livedata.py).

Each data page lists the figures the AI must copy (with exact quotes), sanity limits checked by Python,
and templates that turn verified figures into Hindi HTML. The AI never writes the Hindi text: it only
copies numbers, so a fact-checked number can't arrive wrapped in an invented sentence.

On the Blogger pages the parts that change carry an id ("live-cpi-t1", "live-cpi-latest", ...). Only
those elements and the "आखिरी बार जाँचा गया" date are replaced; everything else on the page is untouched.
"""
import datetime as dt
import html

RED = "#B00014"
MONTHS_HI = ["जनवरी", "फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]
MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
             "november", "december"]
TYPE_HELP = {
    "num": "a number only, no units or commas",
    "pct": "the percentage number only, e.g. 6.09; negative numbers with a minus sign",
    "month": "YYYY-MM",
    "date": "YYYY-MM-DD",
    "quarter": 'financial year and quarter like "2026-27 Q3" (Q1 = April-June, Q2 = July-September, '
               'Q3 = October-December, Q4 = January-March)',
    "text": "short text written exactly as in the document",
}
E = html.escape


# ---------------------------------------------------------------- small helpers
def month_names(m):
    full = MONTHS_EN[m - 1]
    names = {full, full[:3], MONTHS_HI[m - 1]}
    if m == 9:
        names |= {"sept", "सितम्बर"}
    return names


def hi_date(d):
    return f"{d.day} {MONTHS_HI[d.month - 1]} {d.year}"


def en_date(d):
    return d.strftime("%d %B %Y")


def _d(s):
    return dt.date.fromisoformat(s)


def hi_month(ym):
    y, m = map(int, ym.split("-"))
    return f"{MONTHS_HI[m - 1]} {y}"


def add_months(ym, n):
    y, m = map(int, ym.split("-"))
    m += n
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y}-{m:02d}"


def hi_range(a, b):
    a, b = _d(a), _d(b)
    if a.month == b.month:
        return f"{a.day}–{b.day} {MONTHS_HI[a.month - 1]}"
    return f"{a.day} {MONTHS_HI[a.month - 1]} – {b.day} {MONTHS_HI[b.month - 1]}"


def inr(n):
    """Indian digit grouping: 216548 -> 2,16,548."""
    s = str(int(round(float(n))))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return ",".join(([head] if head else []) + parts) + "," + tail


def f2(x):
    """2.1650 -> '2.17'; 9.0 -> '9.00'."""
    return f"{float(x):.2f}"


def num(v):
    return float(str(v).replace(",", ""))


QUARTERS = {
    1: ("अप्रैल-जून", ["april-june", "apr-jun", "april to june", "q1", "first quarter", "अप्रैल-जून", "पहली तिमाही"], "पहली"),
    2: ("जुलाई-सितंबर", ["july-september", "jul-sep", "july to september", "q2", "second quarter", "जुलाई-सितंबर",
                          "दूसरी तिमाही"], "दूसरी"),
    3: ("अक्टूबर-दिसंबर", ["october-december", "oct-dec", "october to december", "q3", "third quarter",
                            "अक्टूबर-दिसंबर", "तीसरी तिमाही"], "तीसरी"),
    4: ("जनवरी-मार्च", ["january-march", "jan-mar", "january to march", "q4", "fourth quarter", "जनवरी-मार्च",
                         "चौथी तिमाही"], "चौथी"),
}


def quarter_words(value):
    return QUARTERS[int(value[-1])][1]


def q_label(value):
    """'2026-27 Q2' -> 'जुलाई-सितंबर 2026'."""
    fy, q = value.split(" Q")
    start = int(fy[:4])
    return f"{QUARTERS[int(q)][0]} {start + 1 if q == '4' else start}"


def tile(value, label):
    return (f'<div style="font-size:22px;font-weight:800;color:{RED};line-height:1.2">{value}</div>'
            f'<div style="font-size:14px;color:#444;margin-top:4px">{label}</div>')


def tiles_row(items):
    t = "".join('<div style="flex:1 1 150px;background:#fff7f7;border:1px solid #f3d3d6;border-radius:10px;padding:12px">'
                f"{tile(a, b)}</div>" for a, b in items)
    return f'<div style="display:flex;flex-wrap:wrap;gap:10px;margin:12px 0">{t}</div>'


def h2(t):
    return f'<h2 style="font-size:21px;margin:26px 0 10px">{t}</h2>'


def note(t):
    return f'<p style="font-size:14px;color:#666;margin:0 0 8px">{t}</p>'


SITE_LABELS = {"mospi.gov.in": "MoSPI", "pib.gov.in": "PIB", "rbi.org.in": "RBI", "gst.gov.in": "GSTN",
               "niftyindices.com": "NSE Indices", "nseindia.com": "NSE"}


def src_items(sources, quotes, static):
    """<li> links: the documents the verified figures were quoted from (official first), then fixed links."""
    used = []
    for q in quotes.values():
        n = q.get("source")
        if isinstance(n, int) and 0 < n <= len(sources) and sources[n - 1] not in used:
            used.append(sources[n - 1])
    used.sort(key=lambda s: not s.get("official"))
    out, domains = [], set()
    for s in used:
        dom = s["source"].replace("www.", "")
        if dom in domains or len(out) >= 3:
            continue
        domains.add(dom)
        label = next((v for k, v in SITE_LABELS.items() if dom.endswith(k)), s["source"])
        out.append(f'<li><a href="{E(s["url"])}" rel="nofollow noopener" target="_blank">{E(label)}: {E(s.get("title", "")[:90])}</a></li>')
    for name, url in static:
        out.append(f'<li><a href="{E(url)}" rel="nofollow noopener" target="_blank">{E(name)}</a></li>')
    return "".join(out)


def pct_word(x, up="ज़्यादा", down="कम"):
    return up if num(x) >= 0 else down


# ================================================================ CPI (महंगाई दर)
def cpi_sanity(v, prev):
    p = []
    cpi, food = num(v["cpi"]), num(v["food"])
    if not 0 <= cpi <= 15:
        p.append(f"महंगाई {cpi}% असामान्य लगती है")
    if not -10 <= food <= 30:
        p.append(f"खाद्य महंगाई {food}% असामान्य लगती है")
    for k in ("rural", "urban"):
        if k in v and abs(num(v[k]) - cpi) > 3:
            p.append(f"{k} {v[k]}% और कुल {cpi}% में बहुत फर्क")
    last = v.get("prev") or prev.get("cpi")
    if last and abs(cpi - num(last)) > 3:
        p.append(f"एक महीने में {last}% से {cpi}%: बदलाव असामान्य रूप से बड़ा")
    if v.get("prev") and prev.get("cpi") and abs(num(v["prev"]) - num(prev["cpi"])) > 0.5:
        p.append(f"पिछले महीने का आंकड़ा {v['prev']}% बताया गया, पेज पर {prev['cpi']}% था")
    return p


def cpi_render(v, prev, sources, quotes):
    mon, ym = hi_month(v["month"]), v["month"]
    nxt = hi_month(add_months(ym, 1))
    last = v.get("prev") or prev.get("cpi")
    cpi = num(v["cpi"])
    real = (1.07 / (1 + cpi / 100) - 1) * 100
    blocks = {
        "live-cpi-t1": tile(f"{v['cpi']}%", f"खुदरा महंगाई, {mon} (शुरुआती आंकड़ा)"),
        "live-cpi-t2": tile(f"{v['food']}%", f"खाने-पीने की महंगाई, {mon}"),
        "live-cpi-t3": (tile(f"{_d(v['next_release']).day} {MONTHS_HI[_d(v['next_release']).month - 1]}", f"{nxt} का आंकड़ा आएगा")
                        if v.get("next_release") else tile("अगले महीने", f"{nxt} का आंकड़ा आएगा")),
        "live-cpi-save": (f"<strong>आपकी बचत पर:</strong> अगर आपकी FD 7% ब्याज दे रही है और महंगाई {v['cpi']}% है, "
                          + (f"तो असल में आपकी खरीदने की ताकत सिर्फ करीब {f2(real)}% बढ़ी।" if real >= 0 else
                             f"तो असल में आपकी खरीदने की ताकत करीब {f2(-real)}% घटी।")
                          + " इसे 'असली रिटर्न' कहते हैं।"),
    }
    band = ("यह RBI की 6% की ऊपरी सीमा से ऊपर है।" if cpi > 6 else
            "यह RBI की 2% की निचली सीमा से नीचे है।" if cpi < 2 else "यह RBI की 2% से 6% की तय सीमा के अंदर है।")
    p1 = (f"MoSPI के शुरुआती आंकड़ों के मुताबिक {mon} में खुदरा महंगाई {v['cpi']}% रही"
          + (f", जो {hi_month(add_months(ym, -1))} में {last}% थी" if last else "") + f"। {band}")
    p2 = f"खाने-पीने की चीज़ों की महंगाई {v['food']}% रही।"
    if v.get("rural") and v.get("urban"):
        p2 += f" गाँवों में महंगाई {v['rural']}% और शहरों में {v['urban']}% रही।"
    if v.get("next_release"):
        p2 += f" {nxt} का आंकड़ा {hi_date(_d(v['next_release']))} को जारी होगा।"
    blocks["live-cpi-latest"] = h2(f"ताज़ा आंकड़ा ({mon})") + f"\n<p>{p1}</p>\n<p>{p2}</p>"
    blocks["live-cpi-src"] = src_items(sources, quotes, [
        ("MoSPI: CPI के सभी प्रेस रिलीज़", "https://www.mospi.gov.in/"),
        ("RBI: मौद्रिक नीति (सभी बयान)", "https://rbi.org.in/scripts/Annualpolicy.aspx")])
    allowed = [f2(real), f2(-real), last or "", add_months(ym, 1)[:4], add_months(ym, -1)[:4]]
    return blocks, allowed


CPI = {
    "kind": "data", "path": "/p/mahangai-dar-cpi-kya-hai.html", "title_hi": "महंगाई दर (CPI)",
    "topic_en": "India's retail inflation (Consumer Price Index, CPI)",
    "what_en": "monthly all-India CPI (combined) inflation figure released by MoSPI/NSO",
    "queries": ["India retail inflation CPI", "खुदरा महंगाई दर"],
    "official_queries": ["site:mospi.gov.in CPI press release", "site:pib.gov.in all India consumer price index inflation"],
    "timelimit": "w",
    "period_field": "month", "period_field_type": "month",
    "fields": [
        {"name": "month", "type": "month", "required": True, "desc": "the month the inflation figure is for"},
        {"name": "cpi", "type": "pct", "required": True, "key": True,
         "desc": "all-India year-on-year retail (CPI combined) inflation rate for that month"},
        {"name": "food", "type": "pct", "required": True, "key": True,
         "desc": "all-India food inflation (CFPI) for that month"},
        {"name": "rural", "type": "pct", "desc": "rural retail inflation for that month"},
        {"name": "urban", "type": "pct", "desc": "urban retail inflation for that month"},
        {"name": "prev", "type": "pct", "desc": "all-India retail inflation for the PREVIOUS month, as stated in the same report"},
        {"name": "next_release", "type": "date", "desc": "date the NEXT month's CPI figure will be released, only if stated"},
    ],
    "describe": lambda per: hi_month(per),
    "sanity": cpi_sanity, "render": cpi_render,
    "confirm_query": lambda v: f"India CPI retail inflation {MONTHS_EN[int(v['month'][5:]) - 1]} {v['month'][:4]}",
}


# ================================================================ Repo rate
def repo_sanity(v, prev):
    p = []
    rate = num(v["rate"])
    before = num(v.get("prev_rate") or prev.get("rate") or rate)
    if not 3 <= rate <= 10:
        p.append(f"रेपो रेट {rate}% असामान्य")
    change = round(rate - before, 2)
    if abs(change) > 1 or round(change * 100) % 5:
        p.append(f"बदलाव {change}% असामान्य")
    if v.get("prev_rate") and prev.get("rate") and abs(num(v["prev_rate"]) - num(prev["rate"])) > 0.001:
        p.append(f"खबर के मुताबिक पहले की दर {v['prev_rate']}%, पेज पर {prev['rate']}% थी")
    if "sdf" in v and abs(num(v["sdf"]) - (rate - 0.25)) > 0.001:
        p.append(f"SDF {v['sdf']}% रेपो से 0.25% कम नहीं है — जाँचें")
    if "msf" in v and abs(num(v["msf"]) - (rate + 0.25)) > 0.001:
        p.append(f"MSF {v['msf']}% रेपो से 0.25% ज़्यादा नहीं है — जाँचें")
    if v.get("next_start") and v.get("next_end"):
        a, b, d = _d(v["next_start"]), _d(v["next_end"]), _d(v["decision_date"])
        if not (d < a <= b and (b - a).days <= 4 and (a - d).days <= 120):
            p.append("अगली बैठक की तारीखें असामान्य")
    return p


def repo_render(v, prev, sources, quotes):
    d = _d(v["decision_date"])
    rate, before = num(v["rate"]), num(v.get("prev_rate") or prev.get("rate") or v["rate"])
    change = round(rate - before, 2)
    nxt_y = _d(v["next_start"]).year
    blocks = {
        "live-repo-t1": tile(f"{v['rate']}%", f"अभी का रेपो रेट ({hi_date(d)} से)" if change else
                             f"अभी का रेपो रेट ({hi_date(d)} को बिना बदलाव)"),
        "live-repo-t3": tile(hi_range(v["next_start"], v["next_end"]), f"अगली MPC बैठक ({nxt_y})"),
        "live-repo-sdf": f"{v['sdf']}%",
    }
    if change:
        p1 = (f"RBI की मौद्रिक नीति समिति (MPC) ने {hi_date(d)} को रेपो रेट {f2(abs(change))}% "
              f"{'बढ़ाकर' if change > 0 else 'घटाकर'} {v['rate']}% कर दिया। इससे पहले यह {f2(before)}% था।")
        p2 = f"इसके साथ SDF दर {v['sdf']}% और MSF दर व बैंक रेट {v['msf']}% हो गए।"
    else:
        p1 = f"RBI की मौद्रिक नीति समिति (MPC) ने {hi_date(d)} को रेपो रेट {v['rate']}% पर बिना बदलाव के रखा।"
        p2 = f"SDF दर {v['sdf']}% और MSF दर व बैंक रेट {v['msf']}% पर बनी रहीं।"
    a, b = _d(v["next_start"]), _d(v["next_end"])
    p2 += (f" अगली बैठक {a.day} से {b.day} {MONTHS_HI[b.month - 1]} {b.year} को तय है।" if a.month == b.month else
           f" अगली बैठक {hi_date(a)} से {hi_date(b)} तक तय है।")
    blocks["live-repo-latest"] = h2(f"ताज़ा फैसला ({MONTHS_HI[d.month - 1]} {d.year})") + f"\n<p>{p1}</p>\n<p>{p2}</p>"
    blocks["live-repo-src"] = src_items(sources, quotes, [
        ("RBI: MPC बैठक की तारीखें 2026-27", "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=62422"),
        ("RBI: मौद्रिक नीति (सभी बयान)", "https://rbi.org.in/scripts/Annualpolicy.aspx")])
    return blocks, [f2(abs(change)), f2(before), str(nxt_y)]


REPO = {
    "kind": "data", "path": "/p/repo-rate-kya-hai.html", "title_hi": "रेपो रेट",
    "topic_en": "the RBI repo rate", "what_en": "monetary policy decision of the RBI Monetary Policy Committee (MPC)",
    "queries": ["RBI repo rate MPC decision", "RBI monetary policy repo rate"],
    "official_queries": ["site:rbi.org.in monetary policy statement resolution of the Monetary Policy Committee"],
    "timelimit": "w",
    "period_field": "decision_date", "period_field_type": "date",
    "fields": [
        {"name": "decision_date", "type": "date", "required": True,
         "desc": "date the RBI ANNOUNCED this policy decision (not a forecast)"},
        {"name": "rate", "type": "pct", "required": True, "key": True, "desc": "policy repo rate after the decision"},
        {"name": "prev_rate", "type": "pct", "desc": "repo rate before this decision, if stated"},
        {"name": "sdf", "type": "pct", "required": True, "desc": "Standing Deposit Facility (SDF) rate after the decision"},
        {"name": "msf", "type": "pct", "required": True, "desc": "Marginal Standing Facility (MSF) rate / Bank Rate after the decision"},
        {"name": "next_start", "type": "date", "required": True, "desc": "first day of the NEXT MPC meeting"},
        {"name": "next_end", "type": "date", "required": True, "desc": "last day of the NEXT MPC meeting"},
    ],
    "describe": lambda per: f"{hi_date(_d(per))} का फैसला",
    "sanity": repo_sanity, "render": repo_render,
    "confirm_query": lambda v: f"RBI repo rate {v['rate']}% {en_date(_d(v['decision_date']))}",
}


# ================================================================ GDP
def gdp_sanity(v, prev):
    p = []
    real, nom = num(v["real_growth"]), num(v["nominal_growth"])
    rv, nv = num(v["real_value"]), num(v["nominal_value"])
    if not -10 <= real <= 20 or not -10 <= nom <= 30:
        p.append(f"बढ़त {real}% / {nom}% असामान्य")
    if not 40 <= rv <= 250 or not 40 <= nv <= 300 or nv <= rv:
        p.append(f"GDP का स्तर ₹{rv} / ₹{nv} लाख करोड़ असामान्य (लाख करोड़ में होना चाहिए)")
    if prev.get("real_value") and abs(rv / num(prev["real_value"]) - 1) > 0.2:
        p.append(f"रियल GDP ₹{rv} लाख करोड़, पिछली तिमाही ₹{prev['real_value']}: फर्क बहुत बड़ा")
    for k in ("agri", "manuf", "constr", "services", "pfce_growth", "gfcf_growth"):
        if k in v and not -30 <= num(v[k]) <= 40:
            p.append(f"{k} {v[k]}% असामान्य")
    for k in ("pfce_share", "gfcf_share"):
        if k in v and not 15 <= num(v[k]) <= 80:
            p.append(f"{k} {v[k]}% असामान्य")
    return p


def gdp_render(v, prev, sources, quotes):
    qv = v["quarter"]
    fy, qn = qv.split(" Q")
    ql = q_label(qv)
    start = int(fy[:4])
    cum_label = {"2": f"अप्रैल-सितंबर {start}", "3": f"अप्रैल-दिसंबर {start}", "4": f"पूरे साल {fy}"}.get(qn)
    t = [(f"₹{v['real_value']} लाख करोड़", f"रियल GDP ({v['real_growth']}% बढ़त)"),
         (f"₹{v['nominal_value']} लाख करोड़", f"नॉमिनल GDP ({v['nominal_growth']}% बढ़त)")]
    if v.get("cum_growth") and cum_label:
        t.append((f"{v['cum_growth']}%", f"{cum_label} में रियल GDP बढ़त"))
    rel = f"MoSPI के {hi_date(_d(v['release_date']))} के प्रेस नोट" if v.get("release_date") else "MoSPI के ताज़ा प्रेस नोट"
    body = [note(f"{rel} के मुताबिक, {ql} ({fy} की {QUARTERS[int(qn)][2]} तिमाही) में:"), tiles_row(t)]
    sect = [(k, n) for k, n in (("agri", "खेती और उससे जुड़े काम"), ("manuf", "मैन्युफैक्चरिंग"),
                                ("constr", "कंस्ट्रक्शन"), ("services", "सेवा क्षेत्र")) if v.get(k)]
    if sect:
        body.append("<p><strong>सेक्टर के हिसाब से (रियल बढ़त):</strong> " +
                    ", ".join(f"{n} {v[k]}%" for k, n in sect) + "।</p>")
    spend = []
    if v.get("pfce_growth"):
        spend.append(f"लोगों का निजी खर्च (PFCE) {v['pfce_growth']}% बढ़ा" +
                     (f" और नॉमिनल GDP में इसका हिस्सा {v['pfce_share']}% रहा" if v.get("pfce_share") else "") + "।")
    if v.get("gfcf_growth"):
        spend.append(f"निवेश (GFCF) {v['gfcf_growth']}% बढ़ा" +
                     (f" और इसका हिस्सा {v['gfcf_share']}% रहा" if v.get("gfcf_share") else "") + "।")
    if spend:
        body.append("<p><strong>खर्च की तरफ से:</strong> " + " ".join(spend) + "</p>")
    nq = QUARTERS[int(qn) % 4 + 1][0]
    nxt = (f"<strong>अगले आंकड़े:</strong> {nq} तिमाही के आंकड़े {hi_date(_d(v['next_date']))} को आने हैं।"
           if v.get("next_date") else
           f"<strong>अगले आंकड़े:</strong> {nq} तिमाही के आंकड़े जारी होते ही यहाँ अपडेट होंगे।")
    blocks = {
        "live-gdp-t1": tile(f"{v['real_growth']}%", f"{ql} में असली GDP की बढ़त"),
        "live-gdp-latest": "\n".join(body),
        "live-gdp-next": nxt,
        "live-gdp-src": src_items(sources, quotes, [
            ("PIB/MoSPI: 2025-26 के GDP के अस्थायी अनुमान (जून 2026)",
             "https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/jun/doc202665884801.pdf")]),
    }
    return blocks, [str(start), str(start + 1), fy]


GDP = {
    "kind": "data", "path": "/p/gdp-kya-hai.html", "title_hi": "GDP",
    "topic_en": "India's quarterly GDP", "what_en": "quarterly GDP estimates released by MoSPI/NSO",
    "queries": ["India GDP growth quarter MoSPI", "India GDP quarterly estimates"],
    "official_queries": ["site:mospi.gov.in press note quarterly estimates of gross domestic product",
                         "site:pib.gov.in quarterly estimates of GDP"],
    "timelimit": "w",
    "period_field": "quarter", "period_field_type": "quarter",
    "fields": [
        {"name": "quarter", "type": "quarter", "required": True, "desc": "the quarter the GDP estimate is for"},
        {"name": "real_growth", "type": "pct", "required": True, "key": True, "desc": "real GDP growth (constant prices) for the quarter"},
        {"name": "real_value", "type": "num", "required": True, "desc": "real GDP for the quarter in LAKH CRORE rupees"},
        {"name": "nominal_growth", "type": "pct", "required": True, "key": True, "desc": "nominal GDP growth (current prices) for the quarter"},
        {"name": "nominal_value", "type": "num", "required": True, "desc": "nominal GDP for the quarter in LAKH CRORE rupees"},
        {"name": "cum_growth", "type": "pct", "desc": "real GDP growth for the financial year so far (April to the end of this quarter)"},
        {"name": "agri", "type": "pct", "desc": "real GVA growth of agriculture, livestock, forestry & fishing in the quarter"},
        {"name": "manuf", "type": "pct", "desc": "real GVA growth of manufacturing in the quarter"},
        {"name": "constr", "type": "pct", "desc": "real GVA growth of construction in the quarter"},
        {"name": "services", "type": "pct", "desc": "real GVA growth of the tertiary (services) sector in the quarter"},
        {"name": "pfce_growth", "type": "pct", "desc": "real growth of private final consumption expenditure (PFCE)"},
        {"name": "pfce_share", "type": "pct", "desc": "share of PFCE in nominal GDP"},
        {"name": "gfcf_growth", "type": "pct", "desc": "real growth of gross fixed capital formation (GFCF)"},
        {"name": "gfcf_share", "type": "pct", "desc": "share of GFCF in nominal GDP"},
        {"name": "release_date", "type": "date", "desc": "date this estimate was released"},
        {"name": "next_date", "type": "date", "desc": "date the NEXT quarterly GDP estimate will be released, only if stated"},
    ],
    "describe": lambda per: q_label(per),
    "sanity": gdp_sanity, "render": gdp_render,
    "confirm_query": lambda v: f"India GDP growth {v['real_growth']}% {v['quarter']}",
}


# ================================================================ GST collections
def _gst_lakh(v):
    return num(v["gross_crore"]) / 100000 if v.get("gross_crore") else num(v["gross_lakh"])


def gst_sanity(v, prev):
    p = []
    if not v.get("gross_crore") and not v.get("gross_lakh"):
        return ["कुल GST संग्रह की रकम नहीं मिली"]
    g = _gst_lakh(v)
    if not 1.2 <= g <= 4:
        p.append(f"संग्रह ₹{g:.2f} लाख करोड़ असामान्य")
    if v.get("gross_crore") and v.get("gross_lakh") and abs(g - num(v["gross_lakh"])) > 0.011:
        p.append(f"करोड़ ({v['gross_crore']}) और लाख करोड़ ({v['gross_lakh']}) के आंकड़े मेल नहीं खाते")
    if not -30 <= num(v["growth"]) <= 60:
        p.append(f"बढ़त {v['growth']}% असामान्य")
    if v.get("ytd_lakh") and num(v["ytd_lakh"]) < g:
        p.append("साल भर का संग्रह एक महीने से कम बताया गया")
    if v.get("net_lakh") and num(v["net_lakh"]) > g:
        p.append("नेट संग्रह ग्रॉस से ज़्यादा बताया गया")
    return p


def gst_render(v, prev, sources, quotes):
    mon, ym = hi_month(v["month"]), v["month"]
    g = _gst_lakh(v)
    last_year = hi_month(add_months(ym, -12))
    big = f"₹{inr(v['gross_crore'])} करोड़" if v.get("gross_crore") else f"₹{v['gross_lakh']} लाख करोड़"
    grow = num(v["growth"])
    t = [(big, f"{mon} में कुल (ग्रॉस) GST संग्रह"),
         (f"{v['growth'].lstrip('-')}%", f"{last_year}" + (f" (₹{v['prev_year_lakh']} लाख करोड़)" if v.get("prev_year_lakh") else "")
          + (" के मुकाबले बढ़त" if grow >= 0 else " के मुकाबले कमी"))]
    fy_start = int(ym[:4]) if int(ym[5:]) >= 4 else int(ym[:4]) - 1
    if v.get("ytd_lakh"):
        t.append((f"₹{v['ytd_lakh']} लाख करोड़", f"अप्रैल-{MONTHS_HI[int(ym[5:]) - 1]} {ym[:4]} का कुल संग्रह" +
                  (f" ({v['ytd_growth'].lstrip('-')}% {pct_word(v['ytd_growth'])})" if v.get("ytd_growth") else "")))
    body = [note("सरकार के जारी किए अस्थायी आंकड़ों के मुताबिक:"), tiles_row(t)]
    if v.get("net_lakh"):
        body.append(f"<p>रिफंड घटाने के बाद {mon} में नेट GST संग्रह ₹{v['net_lakh']} लाख करोड़ रहा" +
                    (f", जो एक साल पहले से {v['net_growth'].lstrip('-')}% {pct_word(v['net_growth'])} है" if v.get("net_growth") else "")
                    + "।</p>")
    blocks = {
        "live-gst-t3": tile(f"₹{f2(g)} लाख करोड़", f"{mon} में कुल GST संग्रह"),
        "live-gst-latest": "\n".join(body),
        "live-gst-src": src_items(sources, quotes, [
            ("GST परिषद की आधिकारिक वेबसाइट", "https://gstcouncil.gov.in/"),
            ("Business Standard: GST परिषद ने 5% और 18% की दो दरें अपनाईं (सितंबर 2025)",
             "https://www.business-standard.com/economy/news/gst-council-adopts-two-rate-structure-with-exemptions-125090301624_1.html")]),
    }
    return blocks, [f2(g), str(fy_start), last_year[-4:]]


GST = {
    "kind": "data", "path": "/p/gst-kya-hai.html", "title_hi": "GST",
    "topic_en": "India's monthly GST collections", "what_en": "monthly gross GST collection figure released by the government",
    "queries": ["GST collection India month gross", "जीएसटी संग्रह"],
    "official_queries": ["site:pib.gov.in GST collection"],
    "timelimit": "w",
    "period_field": "month", "period_field_type": "month",
    "fields": [
        {"name": "month", "type": "month", "required": True, "desc": "the month the collection figure is for"},
        {"name": "gross_crore", "type": "num", "desc": "gross GST collection for the month in CRORE rupees (e.g. 216548), only if stated in crore"},
        {"name": "gross_lakh", "type": "num", "key": True, "tol": 0.011,
         "desc": "gross GST collection for the month in LAKH CRORE rupees (e.g. 2.17)"},
        {"name": "growth", "type": "pct", "required": True, "key": True, "desc": "year-on-year growth of the gross collection"},
        {"name": "prev_year_lakh", "type": "num", "desc": "gross collection in the same month last year, lakh crore"},
        {"name": "ytd_lakh", "type": "num", "desc": "gross collection for the financial year so far (April to this month), lakh crore"},
        {"name": "ytd_growth", "type": "pct", "desc": "growth of the financial-year-so-far collection"},
        {"name": "net_lakh", "type": "num", "desc": "net GST collection (after refunds) for the month, lakh crore"},
        {"name": "net_growth", "type": "pct", "desc": "year-on-year growth of the net collection"},
    ],
    "describe": lambda per: hi_month(per),
    "sanity": gst_sanity, "render": gst_render,
    "confirm_query": lambda v: f"GST collection {MONTHS_EN[int(v['month'][5:]) - 1]} {v['month'][:4]} {v['growth']}%",
}


# ================================================================ Nifty 50 (NSE factsheet)
COMPANIES_HI = {
    "hdfc bank": "HDFC बैंक", "icici bank": "ICICI बैंक", "reliance industries": "रिलायंस इंडस्ट्रीज़",
    "bharti airtel": "भारती एयरटेल", "larsen & toubro": "लार्सन एंड टुब्रो", "state bank of india": "स्टेट बैंक ऑफ इंडिया",
    "infosys": "इंफोसिस", "axis bank": "एक्सिस बैंक", "kotak mahindra bank": "कोटक महिंद्रा बैंक",
    "mahindra & mahindra": "महिंद्रा एंड महिंद्रा", "tata consultancy services": "TCS", "itc": "ITC",
    "bajaj finance": "बजाज फाइनेंस", "hindustan unilever": "हिंदुस्तान यूनिलीवर", "maruti suzuki india": "मारुति सुज़ुकी",
    "sun pharmaceutical industries": "सन फार्मा", "ntpc": "NTPC", "hcl technologies": "HCL टेक",
}
SECTORS_HI = {
    "financial services": "फाइनेंशियल सर्विसेज़", "oil, gas & consumable fuels": "तेल-गैस", "information technology": "IT",
    "automobile and auto components": "ऑटो", "fast moving consumer goods": "FMCG", "telecommunication": "टेलीकॉम",
    "healthcare": "हेल्थकेयर", "construction": "कंस्ट्रक्शन", "metals & mining": "मेटल और माइनिंग",
    "consumer services": "कंज़्यूमर सर्विसेज़", "consumer durables": "कंज़्यूमर ड्यूरेबल्स", "power": "पावर",
    "services": "सर्विसेज़", "construction materials": "कंस्ट्रक्शन मटीरियल", "capital goods": "कैपिटल गुड्स",
}


def _company(name):
    k = name.lower().replace(" ltd.", "").replace(" ltd", "").replace(" limited", "").strip()
    return COMPANIES_HI.get(k, name.replace(" Ltd.", "").replace(" Ltd", "").strip())


def _sector(name):
    return SECTORS_HI.get(name.lower().strip(), name)


def nifty_sanity(v, prev):
    p = []
    w = [num(v[f"top{i}_w"]) for i in range(1, 6)]
    s = [num(v[f"sec{i}_w"]) for i in range(1, 6)]
    if w != sorted(w, reverse=True) or not all(0.5 <= x <= 25 for x in w):
        p.append(f"कंपनियों के वज़न असामान्य: {w}")
    if s != sorted(s, reverse=True) or not all(0.5 <= x <= 60 for x in s):
        p.append(f"सेक्टर के वज़न असामान्य: {s}")
    if "financial" not in v["sec1_name"].lower() or abs(num(v["fin_w"]) - s[0]) > 0.001:
        p.append("फाइनेंशियल सर्विसेज़ सबसे बड़ा सेक्टर नहीं, या उसका वज़न मेल नहीं खाता")
    if not 8 <= num(v["pe"]) <= 45:
        p.append(f"P/E {v['pe']} असामान्य")
    if not -60 <= num(v["ret_1y"]) <= 100 or not -25 <= num(v["ret_5y"]) <= 45 or not 5 <= num(v["incep"]) <= 20:
        p.append(f"रिटर्न असामान्य: 1 साल {v['ret_1y']}, 5 साल {v['ret_5y']}, शुरुआत से {v['incep']}")
    if v.get("tr_5y") and num(v["tr_5y"]) < num(v["ret_5y"]):
        p.append("टोटल रिटर्न कीमत वाले रिटर्न से कम बताया गया (कॉलम गड़बड़?)")
    if prev.get("incep") and abs(num(v["incep"]) - num(prev["incep"])) > 1.5:
        p.append(f"शुरुआत से रिटर्न {prev['incep']}% से {v['incep']}%: एक महीने में बहुत बड़ा बदलाव")
    return p


def nifty_render(v, prev, sources, quotes):
    d = _d(v["date"])
    tops = ", ".join(f"{_company(v[f'top{i}_name'])} ({v[f'top{i}_w']}%)" for i in range(1, 6))
    secs = ", ".join(f"{_sector(v[f'sec{i}_name'])} ({v[f'sec{i}_w']}%)" for i in range(1, 6))
    ret = (f"<p><strong>रिटर्न (सिर्फ कीमत):</strong> पिछले 1 साल में {v['ret_1y']}%, पिछले 5 साल में सालाना औसत {v['ret_5y']}%।"
           + (f" डिविडेंड जोड़कर (टोटल रिटर्न) 5 साल का सालाना औसत {v['tr_5y']}% रहा।" if v.get("tr_5y") else "") + "</p>")
    body = [note(f"NSE Indices की फैक्टशीट के मुताबिक, {hi_date(d)} तक:"),
            tiles_row([(f"{v['fin_w']}%", "वज़न फाइनेंशियल सर्विसेज़ सेक्टर का"), (v["pe"], "P/E अनुपात"),
                       (f"{v['incep']}%", "शुरुआत से सालाना औसत बढ़त (डिविडेंड छोड़कर)")]),
            f"<p><strong>सबसे ज़्यादा वज़न वाली 5 कंपनियाँ:</strong> {tops}।</p>",
            f"<p><strong>सबसे बड़े सेक्टर:</strong> {secs}।</p>", ret,
            '<p style="font-size:14px;color:#666">ये आंकड़े हर महीने बदलते हैं। हम इन्हें समय-समय पर अपडेट करते हैं।</p>']
    return {"live-nifty-latest": "\n".join(body)}, []


NIFTY = {
    "kind": "data", "path": "/p/nifty-kya-hai.html", "title_hi": "निफ्टी 50",
    "topic_en": "the Nifty 50 index (NSE)", "what_en": "Nifty 50 monthly factsheet figures",
    "official_urls": ["https://www.niftyindices.com/Factsheet/Ind_Nifty50.pdf"],
    "queries": [],
    "period_field": "date", "period_field_type": "date",
    "fields": [{"name": "date", "type": "date", "required": True, "desc": "the date of this factsheet (month-end date printed at the top)"}]
    + [f for i in range(1, 6) for f in (
        {"name": f"top{i}_name", "type": "text", "required": True, "desc": f"company with the number {i} highest weight (Top constituents by weightage)"},
        {"name": f"top{i}_w", "type": "pct", "required": True, "key": True, "desc": f"weight (%) of that number {i} company"})]
    + [f for i in range(1, 6) for f in (
        {"name": f"sec{i}_name", "type": "text", "required": True, "desc": f"sector with the number {i} highest weight (Sector Representation)"},
        {"name": f"sec{i}_w", "type": "pct", "required": True, "key": True, "desc": f"weight (%) of that number {i} sector"})]
    + [{"name": "fin_w", "type": "pct", "required": True, "key": True, "desc": "weight (%) of the Financial Services sector"},
       {"name": "pe", "type": "num", "required": True, "key": True, "desc": "P/E ratio (Fundamentals)"},
       {"name": "ret_1y", "type": "pct", "required": True, "desc": "PRICE return, 1 Year column (Index Returns table)"},
       {"name": "ret_5y", "type": "pct", "required": True, "desc": "PRICE return, 5 Years column (CAGR)"},
       {"name": "tr_5y", "type": "pct", "desc": "TOTAL return, 5 Years column (CAGR)"},
       {"name": "incep", "type": "pct", "required": True, "desc": "PRICE return, Since Inception column (CAGR)"}],
    "describe": lambda per: f"{hi_date(_d(per))} की फैक्टशीट",
    "sanity": nifty_sanity, "render": nifty_render,
    "confirm_query": lambda v: f"Nifty 50 factsheet {en_date(_d(v['date']))} P/E {v['pe']}",
}


# ================================================================ rule pages: alerts only
FD_RULES = {
    "kind": "alert", "path": "/p/fd-kya-hai.html", "title_hi": "FD", "topic_en": "bank fixed deposits (FD) in India",
    "queries": ["DICGC deposit insurance limit", "TDS on FD interest limit", "Form 121 TDS FD"],
    "rules_en": ["DICGC insures bank deposits up to Rs 5 lakh per depositor per bank (principal + interest), since 4 Feb 2020",
                 "TDS on bank FD interest applies only above Rs 50,000 a year (Rs 1 lakh for senior citizens)",
                 "Form 121 replaced Forms 15G and 15H from 1 April 2026 (declaration to avoid TDS)"],
}
CREDIT_RULES = {
    "kind": "alert", "path": "/p/credit-score-kya-hai.html", "title_hi": "क्रेडिट स्कोर",
    "topic_en": "credit scores and credit bureaus in India",
    "queries": ["RBI credit information companies rules", "CIBIL credit score RBI new rule"],
    "rules_en": ["Lenders report credit data to credit bureaus every week (since 1 July 2026; every 15 days before)",
                 "Rs 100 per day compensation if a credit report complaint is not resolved within 30 days",
                 "One free full credit report a year from each credit bureau",
                 "Bureaus alert customers by SMS/email when a lender accesses their credit report"],
}
GST_RULES = {
    "kind": "alert", "path": "/p/gst-kya-hai.html", "title_hi": "GST (दरें)", "topic_en": "GST rates in India",
    "queries": ["GST Council meeting rate change", "GST rate change notification CBIC"],
    "rules_en": ["Main GST rates are 5% and 18%, with a special 40% rate for luxury and sin goods (since 22 Sep 2025)",
                 "Personal health and life insurance policies are exempt from GST",
                 "Petrol, diesel, ATF, natural gas and crude oil are outside GST"],
}

PAGES = {"repo": REPO, "cpi": CPI, "gdp": GDP, "gst": GST, "nifty": NIFTY,
         "fd-rules": FD_RULES, "credit-rules": CREDIT_RULES, "gst-rules": GST_RULES}
