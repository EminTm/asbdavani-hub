import os
import re
import json
import requests

try:
    from curl_cffi import requests as c_requests
    HAS_CFFI = True
except Exception:
    HAS_CFFI = False

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/json,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,fa;q=0.8,nl;q=0.7",
}


def get_url(name: str, url: str):
    print(f"\n=== TEST: {name} ===")
    print(f"URL: {url}")
    try:
        if HAS_CFFI:
            r = c_requests.get(url, impersonate="chrome", headers=HEADERS, timeout=20)
        else:
            r = requests.get(url, headers=HEADERS, timeout=20)
        print(f"Status: {r.status_code} | Length: {len(r.text)}")
        title_m = re.search(r"<title[^>]*>(.*?)</title>", r.text, re.I | re.S)
        if title_m:
            print("Title:", re.sub(r"\s+", " ", title_m.group(1)).strip()[:100])
        else:
            print("Preview:", re.sub(r"\s+", " ", r.text[:250]).strip())
        return r
    except Exception as e:
        print(f"ERROR: {e}")
        return None


def find_racing_groups(node, path=""):
    found = []
    if isinstance(node, dict):
        term = str(node.get("termKey", "")).lower()
        sport = str(node.get("sport", "")).lower()
        name = str(node.get("name", ""))
        gid = node.get("id")
        if any(k in term or k in sport or k in name.lower() for k in ["horse", "racing", "trotting", "paarden"]):
            found.append(f"{path} -> id={gid}, termKey={term}, sport={sport}, name={name}")
        for child in node.get("groups", []) or []:
            found.extend(find_racing_groups(child, f"{path}/{term or gid}"))
    elif isinstance(node, list):
        for item in node:
            found.extend(find_racing_groups(item, path))
    return found


def main():
    print(f"curl_cffi available: {HAS_CFFI}")

    hub = os.environ.get("HUB_URL", "").rstrip("/")
    if hub:
        get_url("Cloudflare Worker Hub", f"{hub}/api/races")

    r_asb = get_url("Asbdavani Racecards", "https://asbdavani.app/racecards")
    if r_asb and r_asb.status_code == 200:
        has_next = "__NEXT_DATA__" in r_asb.text or "__next_f" in r_asb.text
        links = re.findall(r'href=["\']([^"\']*racecard[^"\']*)["\']', r_asb.text, re.I)
        print(f"Has Next.js data: {has_next} | Sample links: {links[:5]}")

    r_uni = get_url("Unibet NL Racing Page", "https://www.unibet.nl/betting/racing")
    if r_uni and r_uni.status_code == 200:
        apis = re.findall(r'https://[^"\'\s<>]+(?:kambi|frankel|racing)[^"\'\s<>]*', r_uni.text, re.I)
        print(f"Discovered API hints: {list(dict.fromkeys(apis))[:6]}")

    for op, lang, mkt in [("ubnl", "nl_NL", "NL"), ("ub", "en_GB", "GB")]:
        u = f"https://eu-offering-api.kambicdn.com/offering/v2018/{op}/group.json?lang={lang}&market={mkt}"
        rk = get_url(f"Kambi Group ({op})", u)
        if rk and rk.status_code == 200:
            try:
                data = rk.json()
                hits = find_racing_groups(data.get("group", data))
                print(f"Racing groups found ({len(hits)}):", hits[:8])
            except Exception as e:
                print("JSON parse error:", e)

    get_url("TJK Check", "https://www.tjk.org/TR/YarisSever/Info/Page/GunlukYarisProgrami")


if __name__ == "__main__":
    main()
