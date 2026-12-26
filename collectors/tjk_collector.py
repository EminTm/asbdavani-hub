import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

try:
    from curl_cffi import requests as c_requests
    HAS_CURL_CFFI = True
except Exception:
    HAS_CURL_CFFI = False

HUB_URL = os.environ["HUB_URL"].rstrip("/")
INGEST_SECRET = os.environ["INGEST_SECRET"]
BASE_TJK = "https://www.tjk.org"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8",
}

TR_MAP = str.maketrans("İıŞşĞğÜüÖöÇç", "IiSsGgUuOoCc")

TOOLTIP_RE = re.compile(
    r"(?:kapal[ıi]\s*g[öo]zl[üu]k|dilinin\s*ba[ğg]lanaca[ğg][ıi]n[ıi]|kulakl[ıi]k\s*tak[ıi]laca[ğg][ıi]n[ıi]|"
    r"ring\s*mahalinden|starta\s*kadar|tak[ıi]laca[ğg][ıi]n[ıi]\s*ifade|ba[ğg]lanaca[ğg][ıi]n[ıi]\s*ifade|"
    r"ifade\s*eder).*$",
    re.IGNORECASE,
)
EQUIP_RE = re.compile(r"\b(?:KG|DB|SKG|SK|GKR|YP|ÖG|TGK|DS|BB|K)\b")


def fetch_html(url: str) -> str:
    if HAS_CURL_CFFI:
        r = c_requests.get(url, impersonate="chrome", headers=HEADERS, timeout=25)
        print(f"[curl_cffi] GET {url} -> {r.status_code} ({len(r.text)} chars)")
        r.raise_for_status()
        return r.text
    r = requests.get(url, headers=HEADERS, timeout=25)
    print(f"[requests] GET {url} -> {r.status_code} ({len(r.text)} chars)")
    r.raise_for_status()
    return r.text


def norm_tr(s: str) -> str:
    return (s or "").replace("\u0307", "").translate(TR_MAP).lower().strip()


def slugify(text: str) -> str:
    s = norm_tr(text)
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s or "tjk"


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def clean_tjk_horse_name(raw: str) -> str:
    s = TOOLTIP_RE.sub("", raw or "")
    s = EQUIP_RE.sub("", s)
    return clean(s).strip(" .-")


def parse_float(s: str):
    m = re.search(r"(\d+(?:[.,]\d+)?)", s or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except ValueError:
        return None


def parse_agf(s: str):
    matches = re.findall(r"%\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*%", s or "")
    vals = []
    for g1, g2 in matches:
        raw = g1 or g2
        try:
            v = float(raw.replace(",", "."))
            if 0.0 < v <= 100.0:
                vals.append(v)
        except ValueError:
            pass
    if vals:
        return round(sum(vals) / len(vals), 2)
    return parse_float(s)


def parse_time_sec(s: str):
    m = re.search(r"\b(\d)[.:](\d{2})[.:](\d{2})\b", s or "")
    if not m:
        return None
    return int(m.group(1)) * 60.0 + int(m.group(2)) + int(m.group(3)) / 100.0


def expand_row_cells(tr):
    cells = []
    for cell in tr.find_all(["th", "td"]):
        txt = clean(cell.get_text(" "))
        span = int(cell.get("colspan") or 1)
        cells.append(txt)
        for _ in range(1, span):
            cells.append("")
    return cells


def extract_city_urls(html: str):
    matches = re.findall(
        r'["\']([^"\']*(?:GunlukYarisProgrami|Sehir)[^"\']*SehirId=\d+[^"\']*)["\']',
        html,
        flags=re.IGNORECASE,
    )
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.select("a[href]"):
        href = a.get("href", "")
        if "sehirid=" in href.lower():
            matches.append(href)

    seen_ids = set()
    urls = []
    for raw in matches:
        raw = raw.replace("&amp;", "&").strip()
        sid_m = re.search(r"SehirId=(\d+)", raw, re.I)
        if not sid_m:
            continue
        sid = sid_m.group(1)
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        urls.append(urljoin(BASE_TJK, raw))
    return urls


def extract_track_name(soup: BeautifulSoup, page_url: str) -> str:
    track_m = re.search(r"SehirAdi=([^&]+)", page_url, re.I)
    if track_m:
        name = requests.utils.unquote(track_m.group(1)).replace("+", " ").strip()
        if name:
            return name[:35]

    bad_words = ("yaris programi", "gunluk", "tjk", "anasayfa", "iddaa", "bulten", "sonuclar")
    for sel in [".races-tabs .active", "ul.nav-tabs li.active a", "li.active a[href*='Sehir']", "[data-sehir-adi]", "h2", "h3"]:
        for el in soup.select(sel):
            cand = clean(el.get("data-sehir-adi") or el.get_text(" "))
            cand_norm = norm_tr(cand)
            if 3 <= len(cand) <= 35 and not any(b in cand_norm for b in bad_words) and not re.search(r"\d+\.\s*kosu", cand_norm):
                return cand[:35]
    return "TJK"


def extract_race_context(tbl) -> str:
    chunks = []
    seen = set()
    curr = tbl
    for _ in range(15):
        prev = curr.find_previous(["table", "h2", "h3", "h4", "h5", "p", "div"])
        if not prev or prev.name == "table":
            break
        if tbl in prev.descendants:
            curr = prev
            continue
        t = clean(prev.get_text(" "))
        if t and t not in seen and len(t) < 350:
            seen.add(t)
            chunks.append(t)
            if re.search(r"\d+\.\s*kosu", norm_tr(t)):
                break
        curr = prev
    return " | ".join(reversed(chunks))


def parse_city_page(html: str, page_url: str, race_date: str):
    soup = BeautifulSoup(html, "html.parser")
    track_name = extract_track_name(soup, page_url)

    races_payloads = []
    tables = soup.find_all("table")

    for tbl in tables:
        rows = tbl.find_all("tr")
        if len(rows) < 2:
            continue

        header_idx = -1
        header_norm = []
        for idx_r, tr in enumerate(rows[:8]):
            cells = expand_row_cells(tr)
            normed = [norm_tr(c) for c in cells]
            has_at = any(re.search(r"at\s*ism", c) for c in normed)
            has_jok = any("jokey" in c for c in normed)
            if has_at and has_jok:
                header_idx = idx_r
                header_norm = normed
                break

        if header_idx < 0:
            continue

        idx_name = next((i for i, c in enumerate(header_norm) if re.search(r"at\s*ism", c)), -1)
        idx_jockey = next((i for i, c in enumerate(header_norm) if "jokey" in c), -1)

        def col(pattern):
            return next((i for i, c in enumerate(header_norm) if re.search(pattern, c)), -1)

        idx_num = col(r"^n$|^#$|^no$")
        idx_weight = col(r"siklet")
        idx_owner = col(r"sahip")
        idx_trainer = col(r"antrenor")
        idx_gate = col(r"^st\.?$")
        idx_hp = col(r"^hp$")
        idx_son6 = col(r"son\s*6")
        idx_kgs = col(r"^kgs$")
        idx_s20 = col(r"^s20$")
        idx_best = col(r"en\s*iyi")
        idx_gny = col(r"gny|ganyan")
        idx_agf = col(r"agf")

        norm_ctx = norm_tr(extract_race_context(tbl))
        r_num_m = re.search(r"(\d+)\.\s*kosu", norm_ctx)
        race_number = int(r_num_m.group(1)) if r_num_m else (len(races_payloads) + 1)

        time_m = re.search(r"saat\s*[:.]?\s*(\d{1,2}[:.]\d{2})", norm_ctx)
        start_time = time_m.group(1).replace(".", ":") if time_m else ""

        dist_m = re.search(r"(\d{3,4})\s*(?:m\.?\s*)?(cim|kum|sentetik)", norm_ctx)
        distance_m = int(dist_m.group(1)) if dist_m else None
        surface = ""
        if dist_m:
            s_raw = dist_m.group(2)
            surface = "چمن" if "cim" in s_raw else ("خاکی" if "kum" in s_raw else "سنتتیک")

        horses = []
        for tr in rows[header_idx + 1:]:
            cells = expand_row_cells(tr)
            if len(cells) <= idx_name:
                continue
            raw_name = cells[idx_name]
            low_name = norm_tr(raw_name)
            if not raw_name or any(x in low_name for x in ["toplam", "kosmaz", "withdrawn", "at ismi"]):
                continue

            m_num_name = re.match(r"^(\d{1,2})\s*[.\-)]\s*(?:\((\d{1,2})\)\s*[.\-)]?\s*)?(.+)$", raw_name)
            num_cell = cells[idx_num] if 0 <= idx_num < len(cells) else ""
            number = (re.search(r"\d{1,2}", num_cell).group(0) if re.search(r"\d{1,2}", num_cell) else None) or (
                m_num_name.group(1) if m_num_name else str(len(horses) + 1)
            )
            horse_name = clean_tjk_horse_name(m_num_name.group(3) if m_num_name else raw_name)
            if len(horse_name) < 2 or horse_name.isdigit():
                continue

            def val(i):
                return cells[i] if 0 <= i < len(cells) else ""

            son6 = [10 if ch == "0" else int(ch) for ch in val(idx_son6) if ch.isdigit()]
            gate_val = parse_float(val(idx_gate))
            if gate_val is None and m_num_name and m_num_name.group(2):
                gate_val = float(m_num_name.group(2))

            hp_val = parse_float(val(idx_hp))
            kgs_val = parse_float(val(idx_kgs))
            s20_val = parse_float(val(idx_s20))
            gny_val = parse_float(val(idx_gny))
            agf_val = parse_agf(val(idx_agf))

            horses.append({
                "number": str(number),
                "gate": int(gate_val) if gate_val is not None else None,
                "name": horse_name[:45],
                "weight_kg": parse_float(val(idx_weight)),
                "rating": hp_val if (hp_val is not None and hp_val > 0) else None,
                "recent_digits": son6,
                "days_since_last": int(kgs_val) if (kgs_val is not None and kgs_val > 0) else None,
                "best_time_sec": parse_time_sec(val(idx_best)),
                "s20_score": int(s20_val) if (s20_val is not None and s20_val > 0) else None,
                "jockey": val(idx_jockey),
                "trainer": val(idx_trainer),
                "owner": val(idx_owner),
                "odds": gny_val if (gny_val is not None and gny_val > 1.0) else None,
                "pct": agf_val if (agf_val is not None and agf_val > 0) else None,
            })

        if len(horses) >= 2:
            race_id = f"{race_date}_{slugify(track_name)}_r{race_number}"
            races_payloads.append({
                "race_id": race_id,
                "race_date": race_date,
                "track": track_name,
                "race_number": race_number,
                "title": f"{track_name} — {race_number}. Koşu",
                "distance_m": distance_m,
                "surface": surface,
                "start_time": start_time,
                "source": "tjk",
                "horses": horses,
            })

    print(f"Parsed {track_name}: {len(races_payloads)} races")
    return races_payloads


def main():
    tr_now = datetime.now(timezone(timedelta(hours=3)))
    race_date = tr_now.strftime("%Y-%m-%d")
    program_url = f"{BASE_TJK}/TR/YarisSever/Info/Page/GunlukYarisProgrami"

    main_html = fetch_html(program_url)
    city_urls = extract_city_urls(main_html)
    print(f"Found {len(city_urls)} city URLs")

    all_payloads = []
    seen_race_ids = set()

    # صفحه اصلی SehirAdi ندارد و نام پیست را اشتباه (TJK) می‌گیرد؛
    # فقط وقتی parse شود که هیچ لینک شهری پیدا نشده باشد تا کورس تکراری ساخته نشود.
    if not city_urls:
        for p in parse_city_page(main_html, program_url, race_date):
            if p["race_id"] not in seen_race_ids:
                seen_race_ids.add(p["race_id"])
                all_payloads.append(p)

    for cu in city_urls:
        try:
            html = fetch_html(cu)
            for p in parse_city_page(html, cu, race_date):
                if p["race_id"] not in seen_race_ids:
                    seen_race_ids.add(p["race_id"])
                    all_payloads.append(p)
        except Exception as e:
            print(f"Skip city {cu}: {e}")

    print(f"Collected {len(all_payloads)} TJK races for {race_date}")
    failed = 0
    for payload in all_payloads:
        try:
            res = requests.post(
                f"{HUB_URL}/api/ingest",
                json=payload,
                headers={"Authorization": f"Bearer {INGEST_SECRET}"},
                timeout=20,
            )
            print(payload["race_id"], res.status_code, res.text[:100])
            if res.status_code >= 400:
                failed += 1
        except requests.RequestException as e:
            failed += 1
            print(f"Ingest failed {payload['race_id']}: {e}")
    if failed:
        raise SystemExit(f"{failed} TJK races failed to ingest")


if __name__ == "__main__":
    main()
