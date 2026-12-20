"""Registra il traffico fetch/xhr del webgame in captured_traffic.json."""
import json, os, time
from urllib.parse import urlparse
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

load_dotenv()
URL = os.getenv("GAME_URL", "https://norelecbot.norelec.it/")
USER = os.getenv("GAME_USERNAME", "")
PWD = os.getenv("GAME_PASSWORD", "")
OUT = "captured_traffic.json"
ANALYTICS = ("google-analytics", "googletagmanager", "doubleclick", "facebook",
             "hotjar", "sentry", "clarity.ms", "cloudflareinsights")

records = []


def save():
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context("./browser_profile", headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def on_response(resp):
            try:
                req = resp.request
                if req.resource_type not in ("fetch", "xhr"):
                    return
                if any(a in urlparse(req.url).netloc for a in ANALYTICS):
                    return
                try:
                    txt = resp.text()
                    try:
                        body = json.loads(txt)
                    except ValueError:
                        body = txt
                except Exception:
                    body = None
                try:
                    cookies = ctx.cookies()
                except Exception:
                    cookies = []
                records.append({
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "url": req.url, "method": req.method,
                    "request_headers": req.all_headers() if False else dict(req.headers),
                    "post_data": req.post_data,
                    "status": resp.status,
                    "response_headers": dict(resp.headers),
                    "response_body": body,
                    "cookies": cookies,
                })
                save()
            except Exception as e:
                print("capture error:", e)

        ctx.on("response", on_response)
        page.goto(URL)
        page.wait_for_timeout(2000)

        # Login automatico best-effort
        try:
            pw = page.locator("input[type=password]").first
            if pw.count() and pw.is_visible():
                user = page.locator(
                    "input[type=email], input[name*=user i], input[name*=mail i], "
                    "input[id*=user i], input[id*=mail i], input[type=text]").first
                user.fill(USER)
                pw.fill(PWD)
                pw.press("Enter")
                print("Login inviato. Se compare Captcha/2FA, risolvilo a mano.")
        except Exception as e:
            print("Login automatico fallito, fai il login a mano:", e)

        print("Browser aperto: esegui le azioni di gioco. Chiudi la finestra per terminare.")
        try:
            while ctx.pages:
                page.wait_for_timeout(500) if not page.is_closed() else time.sleep(0.5)
        except Exception:
            pass
        finally:
            save()
            print(f"Salvate {len(records)} richieste in {OUT}")
            try:
                ctx.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
