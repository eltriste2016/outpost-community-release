"""Optional Playwright smoke test with synthetic GPS and temporary data only.

Run from the repository root with Playwright and its Chromium installed.
"""
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from drivers.dashboard import Dashboard
from drivers.map_server import make_server


def main():
    from playwright.sync_api import sync_playwright
    with tempfile.TemporaryDirectory() as directory:
        fix = {'ok': True, 'fix': True, 'lat': 0., 'lon': 0., 'sats': 8,
               'hdop': 1., 'snr': 40, 'speed_kmh': 5., 'systems': {'GPS': {'used': 8, 'seen': 10}}}
        gps = SimpleNamespace(snapshot=lambda: dict(fix))
        dashboard = Dashboard(directory, gps)
        dashboard.start_worker()
        with make_server(None, directory, gps, port=0, dashboard=dashboard) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f'http://127.0.0.1:{server.server_port}'
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch()
                    page = browser.new_page(viewport={'width': 1280, 'height': 900}, accept_downloads=True)
                    errors, external = [], []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    def local_only(route):
                        if route.request.url.startswith(url + '/'):
                            route.continue_()
                        else:
                            external.append(route.request.url)
                            route.abort()
                    page.route('**/*', local_only)
                    page.goto(url)
                    page.wait_for_function("document.querySelector('#receiver').textContent==='Connected'")
                    page.get_by_role('button', name='Use GPS fix').click()
                    page.locator('#wp-name').fill('Synthetic test')
                    page.get_by_role('button', name='Save waypoint').click()
                    page.get_by_role('button', name='Synthetic test', exact=True).wait_for()
                    page.get_by_role('button', name='Synthetic test', exact=True).click()
                    page.get_by_role('button', name='Start recording').click()
                    page.wait_for_function("document.querySelector('#record-state').textContent.includes('Recording requested')")
                    page.wait_for_function("document.querySelector('#point-count').textContent==='1 points'")
                    page.get_by_role('button', name='Stop / save').click()
                    page.wait_for_function("document.querySelector('#record-state').textContent==='Not recording'")
                    with page.expect_download() as download:
                        page.get_by_text('Export GPX').click()
                    assert download.value.suggested_filename == 'outpost-track.gpx'
                    assert '<trkpt' in Path(download.value.path()).read_text()
                    page.on('dialog', lambda dialog: dialog.accept())
                    page.get_by_role('button', name='Remove Synthetic test').click()
                    page.get_by_role('button', name='Synthetic test', exact=True).wait_for(state='detached')
                    page.get_by_role('button', name='Zoom in').click()
                    page.wait_for_function("document.querySelector('#zoom').textContent==='Zoom 3'")
                    page.get_by_role('button', name='GPS position').click()
                    page.get_by_role('button', name='Map center').click()
                    page.set_viewport_size({'width': 390, 'height': 844})
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    assert not errors, errors
                    assert not external, external
                    browser.close()
                    print('Dashboard browser smoke test passed')
            finally:
                server.shutdown()
                thread.join()
                dashboard.close()


if __name__ == '__main__':
    main()
