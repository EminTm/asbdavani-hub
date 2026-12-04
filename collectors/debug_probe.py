import re
from bs4 import BeautifulSoup
from curl_cffi import requests as c_requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8",
}

print("=== 1. TJK STRUCTURE ===")
r_tjk = c_requests.get("https://www.tjk.org/TR/YarisSever/Info/Page/GunlukYarisProgrami", impersonate="chrome", headers=HEADERS, timeout=25)
soup = BeautifulSoup(r_tjk.text, "html.parser")
print("Tables count:", len(soup.find_all("table")), "| Iframes:", [i.get("src") for i in soup.find_all("iframe")])
tjk_urls = re.findall(r'[^\s"\'<>]*(?:Sehir|GunlukYaris|Program|YarisSever)[^\s"\'<>]*', r_tjk.text, re.I)
for u in list(dict.fromkeys(tjk_urls))[:20]:
    print("TJK URL:", u)
lines = [x.strip() for x in soup.get_text("\n").splitlines() if x.strip()]
print("TJK first 20 text lines:", lines[:20])

print("\n=== 2. UNIBET RACING STRUCTURE ===")
r_uni = c_requests.get("https://www.unibet.nl/betting/racing", impersonate="chrome", headers=HEADERS, timeout=25)
uni_urls = re.findall(r'https://[^\s"\'<>]+', r_uni.text)
interesting = [u for u in dict.fromkeys(uni_urls) if any(k in u.lower() for k in ["api", "kambi", "frankel", "racing", "graphql", "pferd", "paard"])]
for u in interesting[:20]:
    print("UNIBET URL:", u)
