"""Exercise the shipped console in CI with a local test server and disposable accounts."""
from contextlib import contextmanager
from shutil import which
import socket
from threading import Thread
import time

from playwright.sync_api import expect, sync_playwright
import uvicorn

from identity import credentials
from server import create_app


@contextmanager
def local_service(passwords):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = "http://127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(
            create_app(passwords), log_level="error", access_log=False, proxy_headers=False,
        ))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Local lab did not start")
                time.sleep(0.05)
            yield url
        finally:
            server.should_exit = True
            thread.join(5)


def main():
    passwords = credentials()
    with local_service(passwords) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=which("google-chrome") or which("chromium"))
        errors = []

        def sign_in(user):
            page = browser.new_page()
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.goto(url)
            page.locator("#username").select_option(user)
            page.locator("#password").fill(passwords[user])
            page.locator("#login button").click()
            expect(page.locator("#identity")).to_contain_text(user)
            return page

        staff = sign_in("alex")
        staff.locator("#search button[type=submit]").click()
        expect(staff.locator(".answer")).to_contain_text("SEC-07")
        admin = sign_in("robin")
        admin.get_by_role("button", name="Revoke SEC-07 for alex").click()
        expect(admin.locator("#active-grants")).to_contain_text("No active grants")
        staff.locator("#search button[type=submit]").click()
        expect(staff.locator(".answer")).to_contain_text("GEN-01")
        expect(staff.locator("#response")).not_to_contain_text("SEC-07")
        analyst = sign_in("jo")
        analyst.locator('[data-view="audit"]').click()
        expect(analyst.locator("#events")).to_contain_text("revoke")
        with analyst.expect_download() as download:
            analyst.locator("#export").click()
        assert download.value.suggested_filename.endswith(".ndjson")
        staff.locator("#logout").click()
        expect(staff.locator("#response")).to_be_empty()
        page = browser.new_page(viewport={"width": 390, "height": 850})
        page.goto(url + "/replay")
        expect(page.locator(".frame.c")).to_be_visible()
        page.locator('label[for="d"]').click()
        expect(page.locator(".frame.d")).to_be_visible()
        expect(page.locator(".frame.c")).to_be_hidden()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
