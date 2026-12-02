"""WooCommerce leyendo las páginas de categoría (HTML), para productos que la API pública no lista.

Sirve para marcas como Almost Real en hotwheelsspain.com: están en la web pero no salen en
/wp-json/wc/store/v1/products. Funciona con el HTML estándar de WooCommerce (li.product).
"""
import html
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..detect import looks_preorder
from ..models import Item
from .prestashop import parse_price

SOLD_RE = re.compile(r"agotado|sin existencias|out of stock|sold out", re.I)


def _slug(url):
    m = re.search(r"/category/([^/?#]+)", url) or re.search(r"/([^/?#]+)/?(?:[?#].*)?$", url)
    return m.group(1) if m else ""


def _img(tag):
    if not tag:
        return None
    for a in ("data-lazy-src", "data-src", "data-original", "src"):
        v = tag.get(a)
        if v and not v.startswith("data:"):
            return v
    ss = tag.get("srcset") or tag.get("data-srcset")
    if ss:
        return ss.split(",")[0].strip().split(" ")[0]
    return None


def _page_url(url, page):
    if page == 1:
        return url
    base, _, q = url.partition("?")
    return base.rstrip("/") + f"/page/{page}/" + (f"?{q}" if q else "")


def parse_page(text, src, cat_url, cat_name=""):
    soup = BeautifulSoup(text, "html.parser")
    h1 = soup.find("h1")
    cat_name = cat_name or (h1.get_text(" ", strip=True) if h1 else "")
    cats = "|" + "|".join(x for x in (_slug(cat_url), cat_name) if x) + "|"
    out = []
    cands = [li for li in soup.select("li.product, div.product.type-product, li.type-product")
             if not li.find_parent(class_=re.compile(r"related|upsells|cross-sells|widget|carousel|slider|swiper", re.I))]
    # "Mostrando los 4 resultados" / "Mostrando 1–24 de 100 resultados": la parrilla principal tiene solo esos
    rc = soup.select_one(".woocommerce-result-count")
    if rc:
        t = rc.get_text(" ", strip=True)
        m = re.search(r"(\d+)\s*[–-]\s*(\d+)", t)
        n = (int(m.group(2)) - int(m.group(1)) + 1) if m else None
        if n is None:
            m = re.search(r"(\d+)\s*resultados?", t, re.I) or re.search(r"\b(\d+)\b", t)
            n = int(m.group(1)) if m else None
        if n:
            cands = cands[:n]
    for li in cands:
        a = li.select_one("a.woocommerce-LoopProduct-link") or li.select_one("a[href]")
        if not a or not a.get("href"):
            continue
        url = urljoin(cat_url, a["href"])
        t = li.select_one(".woocommerce-loop-product__title, h2, h3, .product-title")
        title = html.unescape((t.get_text(" ", strip=True) if t else a.get("title") or "")).strip()
        if not title:
            continue
        btn = li.select_one("[data-product_id]")
        pid = btn.get("data-product_id") if btn else None
        if not pid:
            m = re.search(r"\bpost-(\d+)\b", " ".join(li.get("class") or []))
            pid = m.group(1) if m else None
        if not pid:
            pid = _slug(url)
        price_tag = li.select_one(".price ins .amount, .price .amount, .price")
        text_all = li.get_text(" ", strip=True)
        classes = " ".join(li.get("class") or [])
        if src.preorder or looks_preorder(text_all):
            status = "preorder"
        elif "outofstock" in classes or SOLD_RE.search(text_all):
            status = "soldout"
        else:
            status = "available"
        out.append(Item(key=str(pid), title=title, url=url, image=_img(li.select_one("img")),
                        price=parse_price(price_tag.get_text() if price_tag else None),
                        currency=src.currency, status=status, extra_text=text_all,
                        categories=cats))
    return out


def fetch(http, src):
    items, seen = [], {}
    for cat_url in (src.categories or [src.url]):
        for page in range(1, src.max_pages + 1):
            r = http.get(_page_url(cat_url, page))
            if r.status_code == 404:
                break
            r.raise_for_status()
            parsed = parse_page(r.text, src, cat_url)
            new = 0
            for it in parsed:
                old = seen.get(it.key)
                if old:   # mismo producto en otra categoría: sumar categorías
                    if it.categories not in old.categories:
                        old.categories = old.categories.rstrip("|") + it.categories
                    continue
                seen[it.key] = it
                items.append(it)
                new += 1
            if not new:
                break
    return items
