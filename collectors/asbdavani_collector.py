import os
import re
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup

try:
    from curl_cffi import requests as c_requests
    HAS_CFFI = True
except Exception:
    HAS_CFFI = False

HUB_URL = os.environ["HUB_URL"].rstrip("/")
INGEST_SECRET = os.environ["INGEST_SECRET"]
BASE_URL = "https://asbdavani.app"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8",
}

DIGIT_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩\u00a0", "01234567890123456789 ")


def fetch_html(url: str) -> str:
    if HAS_CFFI:
        r = c_requests.get(url, impersonate="chrome", headers=HEADERS, timeout=25)
    else:
        r = requests.get(url, headers=HEADERS, timeout=25)
    r.raise_for_status()
    return r.text


def to_ascii(s: str) -> str:
    return (s or "").translate(DIGIT_TRANS)


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> str:
    jy += 1595
    days = -355668 + (365 * jy) + ((jy // 33) * 8) + (((jy % 33) + 3) // 4) + jd
    if jm < 7:
        days += (jm - 1) * 31
    else:
        days += ((jm - 7) * 30) + 186
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    sal_a = [0, 31, 29 if ((gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0)) else 28,
             31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 0
    while gm < 13 and gd > sal_a[gm]:
        gd -= sal_a[gm]
        gm += 1
    return f"{gy:04d}-{gm:02d}-{gd:02d}"


def extract_race_date(lines, default_date: str) -> str:
    head = "\n".join(lines[:40])
    gm = re.search(r"\b(202[4-9])-(\d{1,2})-(\d{1,2})\b", head)
    if gm:
        return f"{int(gm.group(1)):04d}-{int(gm.group(2)):02d}-{int(gm.group(3)):02d}"
    jm = re.search(r"\b(140[3-9])[/\-](\d{1,2})[/\-](\d{1,2})\b", head)
    if jm:
        try:
            return jalali_to_gregorian(int(jm.group(1)), int(jm.group(2)), int(jm.group(3)))
        except Exception:
            pass
    return default_date


def parse_time_sec(text: str):
    m = re.search(r"\b(\d):(\d{2})\.(\d{2,3})\b", text or "")
    if not m:
        return None
    mins = int(m.group(1))
    secs = int(m.group(2))
    ms_str = m.group(3)
    ms = int(ms_str) / (1000.0 if len(ms_str) == 3 else 100.0)
    return mins * 60.0 + secs + ms


def extract_clean_form(text: str):
    m = re.search(r"(\d{1,3})\s*-\s*(\d{1,2})\s*-\s*(\d{1,2})\s*/\s*(\d{1,3})", text or "")
    if not m:
        return None
    w, p, s, n = int(m.group(1)), int(m.group(2)), int(m.group(3)), max(1, int(m.group(4)))
    if w > n and w >= 10:
        w %= 10
    return f"{w}-{p}-{s}/{n}"


def is_noise_tail_line(ln: str) -> bool:
    if len(ln) < 2 or ln.isdigit():
        return True
    if ln in ("/", "-", "ن", "م", "kg", "Kg", "KG"):
        return True
    if "روز قبل" in ln:
        return True
    if re.match(r"^\d:\d{2}\.\d{2,3}$", ln):
        return True
    if re.match(r"^\d+(?:-\d+)+(?:/\d+)?$", ln):
        return True
    if re.match(r"^\d+(?:\.\d+)?$", ln):
        return True
    return False


def parse_vertical_blocks(lines):
    anchors = []
    for k in range(2, len(lines) - 2):
        if lines[k] == "/" and lines[k + 2] in ("ن", "م"):
            if re.search(r"[\u0600-\u06FFa-zA-Z]", lines[k - 1]) and re.search(r"[\u0600-\u06FFa-zA-Z]", lines[k + 1]):
                anchors.append(k)
    if len(anchors) < 2:
        return []

    footer_idx = next((i for i, l in enumerate(lines) if i > anchors[0] and l in ("سایت اسبدوانی", "دسترسی سریع")), len(lines))
    horses = []
    for pos, slash_idx in enumerate(anchors):
        name_idx = slash_idx - 2
        if name_idx < 0 or name_idx >= footer_idx:
            continue
        horse_name = lines[name_idx].strip()
        if len(horse_name) < 2 or horse_name == "مالک / مربی / چابکسوار":
            continue

        next_idx = min(anchors[pos + 1] - 2, footer_idx) if pos + 1 < len(anchors) else footer_idx
        block = lines[name_idx:next_idx]

        weight_kg = None
        ior = None
        kg_idx = next((i for i, x in enumerate(block) if x.lower() == "kg"), -1)
        if kg_idx > 0:
            try:
                w = float(block[kg_idx - 1])
                if 40.0 <= w <= 75.0:
                    weight_kg = w
            except ValueError:
                pass
            if kg_idx + 1 < len(block):
                try:
                    r_val = float(block[kg_idx + 1])
                    if 0.0 <= r_val <= 150.0:
                        ior = r_val
                except ValueError:
                    pass

        days_ago = None
        recent_digits = []
        days_idx = next((i for i, x in enumerate(block) if "روز قبل" in x), -1)
        if days_idx >= 0:
            dm = re.search(r"(\d{1,4})\s*روز\s*قبل", block[days_idx])
            if dm:
                days_ago = int(dm.group(1))
            elif days_idx > 0 and block[days_idx - 1].isdigit():
                days_ago = int(block[days_idx - 1])
            nxt = block[days_idx + 1] if days_idx + 1 < len(block) else ""
            if re.match(r"^\d+(?:-\d+)+$", nxt):
                recent_digits = [int(x) for x in nxt.split("-") if x.isdigit()]

        form_str = None
        form_end = -1
        for b in range(4, max(4, len(block) - 6)):
            if block[b + 1] == "-" and block[b + 3] == "-" and block[b + 5] == "/":
                if all(block[x].isdigit() for x in (b, b + 2, b + 4, b + 6)):
                    form_str = f"{block[b]}-{block[b + 2]}-{block[b + 4]}/{block[b + 6]}"
                    form_end = b + 6
                    break
        if not form_str:
            form_str = extract_clean_form(" ".join(block))

        p_start = form_end + 1 if form_end >= 0 else max(5, days_idx + 1)
        tail = [ln for ln in block[p_start:] if not is_noise_tail_line(ln)]
        best_time = next((t for t in (parse_time_sec(x) for x in block) if t is not None), None)

        horses.append({
            "number": str(len(horses) + 1),
            "gate": None,
            "name": horse_name[:40],
            "weight_kg": weight_kg,
            "rating": ior,
            "form_string": form_str,
            "recent_digits": recent_digits,
            "days_since_last": days_ago,
            "best_time_sec": best_time,
            "owner": tail[0] if len(tail) > 0 else "",
            "trainer": tail[1] if len(tail) > 1 else "",
            "jockey": tail[2] if len(tail) > 2 else "",
        })
    return horses


def parse_round_page(html: str, card_id: str, round_num: int, default_date: str):
    soup = BeautifulSoup(html, "html.parser")
    text = to_ascii(soup.get_text("\n"))
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    dist_m = None
    surface = ""
    for i in range(min(len(lines), 80)):
        pair = f"{lines[i]} {lines[i + 1]}" if i + 1 < len(lines) else lines[i]
        if dist_m is None:
            dm = re.search(r"(\d{3,4})\s*متر", pair)
            if dm and 800 <= int(dm.group(1)) <= 4000:
                dist_m = int(dm.group(1))
        if not surface:
            if "چمن" in lines[i]:
                surface = "چمن"
            elif "خاکی" in lines[i]:
                surface = "خاکی"

    horses = parse_vertical_blocks(lines)
    if len(horses) < 2:
        return None

    race_date = extract_race_date(lines, default_date)
    week_title = next((l for l in lines if "هفته" in l and len(l) < 65), "مسابقات اسبدوانی ایران")
    title = f"{week_title} — دور {round_num}"
    return {
        "race_id": f"{race_date}_asb_{card_id[:10]}_r{round_num}",
        "race_date": race_date,
        "track": week_title[:35],
        "race_number": round_num,
        "title": title,
        "distance_m": dist_m,
        "surface": surface,
        "start_time": "",
        "source": "asbdavani",
        "horses": horses,
    }


def main():
    ir_now = datetime.now(timezone(timedelta(hours=3, minutes=30)))
    default_date = ir_now.strftime("%Y-%m-%d")

    home_html = fetch_html(f"{BASE_URL}/racecards")
    card_ids = list(dict.fromkeys(re.findall(r"/racecards/([a-zA-Z0-9]{10,})", home_html)))
    print(f"Found {len(card_ids)} Asbdavani cards: {card_ids[:5]}")

    all_payloads = []
    for cid in card_ids[:3]:
        seen_round_names = set()
        for r_num in range(1, 10):
            url = f"{BASE_URL}/racecards/{cid}?round={r_num}"
            try:
                html = fetch_html(url)
                p = parse_round_page(html, cid, r_num, default_date)
                if not p:
                    break
                names_sig = tuple(h["name"] for h in p["horses"])
                if names_sig in seen_round_names:
                    break
                seen_round_names.add(names_sig)
                all_payloads.append(p)
            except Exception as e:
                print(f"Stop {url}: {e}")
                break

    print(f"Collected {len(all_payloads)} Asbdavani races")
    failed = 0
    for payload in all_payloads:
        try:
            res = requests.post(
                f"{HUB_URL}/api/ingest",
                json=payload,
                headers={"Authorization": f"Bearer {INGEST_SECRET}"},
                timeout=20,
            )
            print(payload["race_id"], res.status_code, res.text[:120])
            if res.status_code >= 400:
                failed += 1
        except requests.RequestException as e:
            failed += 1
            print(f"Ingest failed {payload['race_id']}: {e}")
    if failed:
        raise SystemExit(f"{failed} Asbdavani races failed to ingest")


if __name__ == "__main__":
    main()
