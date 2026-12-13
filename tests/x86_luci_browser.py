"""Authenticated, disconnected browser acceptance of the packages in a built image.

Run after SHA-verifying the artifact and creating vm/fresh.img. Not a WAN,
physical-hardware, upgrade, account, or service-traffic test. Statuses for page
loads and saved settings are deliberately independent.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import time
from urllib.parse import urlsplit

PREFIX = "/cgi-bin/luci/"
REPORT = Path("report")
PKG = re.compile(r"luci-app-[a-zA-Z0-9.+_-]+")
METADATA = re.compile(r"/(?:usr/share/luci/menu\.d/[a-zA-Z0-9.+_/-]+\.json|usr/lib/lua/luci/controller/[a-zA-Z0-9.+_/-]+\.lua)")
ROUTE = re.compile(r"admin(?:/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)+")
SAFE_ACTIONS = {"view", "cbi", "template", "form"}
# These are not setting forms, even though they have authenticated menus.
NO_SETTING_FORM = {
    "luci-app-immortal-release": "Action-only release page; no configuration form; download/flash not clicked.",
    "luci-app-filemanager": "Filesystem action page; no app configuration form.",
    "luci-app-package-manager": "Package action page; package installation/removal not tested.",
    "luci-app-store": "Package action page; package installation/removal not tested.",
    "luci-app-partexp": "Disk expansion is an action, not a safe configuration save.",
    "luci-app-diskman": "Disk/partition operations are not a safe save fixture.",

}
# Only these audited, synthetic values are mutated. A staged LuCI save is
# distinct from Apply and independent committed-file readback.
CASES = {
    "luci-app-advancedplus": ("admin/system/advancedplus/advancedset", "advancedplus", "@basic[0]", "wizard", "flag", "staged"),
    "luci-app-gecoosac": ("admin/services/gecoosac", "gecoosac", "config", "showtip", "flag", "commit"),
    "luci-app-turboacc": ("admin/network/turboacc", "turboacc", "config", "enabled", "flag", "staged"),
    "luci-app-dockerman": ("admin/services/dockerman/configuration", "dockerd", "globals", "ps_flags", "text", "commit"),
}
# These fixtures were audited against the same actual 25.12.2 rootfs. Values
# are intentionally non-secret, and committed service cases require the
# matching daemon to remain disabled. Other cases exercise Save, never Apply.
CASES.update({
    "luci-app-adguardhome": ("admin/services/adguardhome", "adguardhome", "config", "verbose", "flag", "commit", None, ("config", "enabled", "0")),
    "luci-app-argon-config": ("admin/system/argon-config", "argon", "@global[0]", "blur", "text", "commit", ("6", "7"), None),
    "luci-app-arpbind": ("admin/network/arpbind", "arpbind", "@arpbind[0]", "ipaddr", "text", "staged", ("192.0.2.81", "192.0.2.82"), ("@arpbind[0]", "enabled", "0")),
    "luci-app-bandix": ("admin/network/bandix/settings", "bandix", "general", "port", "text", "staged", ("8687", "8688"), None),
    "luci-app-ddns": ("admin/services/ddns", "ddns", "global", "ddns_loglines", "text", "staged", ("251", "252"), None),
    "luci-app-dufs": ("admin/services/dufs", "dufs", "config", "path_prefix", "text", "commit", ("/luci-ci-a", "/luci-ci-b"), ("config", "enabled", "0")),
    "luci-app-lucky": ("admin/services/lucky/config", "lucky", "lucky", "delay", "text", "commit", ("8", "9"), ("lucky", "enabled", "0")),
    "luci-app-mosdns": ("admin/services/mosdns/basic", "mosdns", "config", "cache_size", "text", "commit", ("4097", "4098"), ("config", "enabled", "0")),
    "luci-app-mwan3": ("admin/network/mwan3/globals", "mwan3", "globals", "logging", "flag", "staged", None, None),
    "luci-app-rtp2httpd": ("admin/services/rtp2httpd", "rtp2httpd", "@instance[0]", "maxclients", "text", "commit", ("17", "18"), ("@instance[0]", "enabled", "0")),
    "luci-app-rustdesk-server": ("admin/services/rustdesk-server", "rustdesk-server", "hbbs", "always_use_relay", "flag", "staged", None, ("hbbs", "enabled", "0")),
    "luci-app-samba4": ("admin/nas/samba4", "samba4", "@samba[0]", "description", "text", "staged", ("LuCI CI fixture A", "LuCI CI fixture B"), None),
    "luci-app-ttyd": ("admin/system/ttyd/config", "ttyd", "@ttyd[0]", "max_clients", "text", "staged", ("4", "5"), None),
    "luci-app-udpxy": ("admin/services/udpxy", "udpxy", "@udpxy[0]", "verbose", "flag", "commit", None, ("@udpxy[0]", "disabled", "1")),
    "luci-app-uhttpd": ("admin/services/uhttpd", "uhttpd", "main", "script_timeout", "text", "staged", ("61", "62"), None),
    "luci-app-upnp": ("admin/services/upnp", "upnpd", "config", "log_output", "flag", "commit", None, ("config", "enabled", "0")),
    "luci-app-zerotier": ("admin/vpn/zerotier/config", "zerotier", "global", "port", "text", "staged", ("9994", "9995"), ("global", "enabled", "0")),
})
# App front doors checked against this image's exported menu files/controllers.
# Only one authenticated landing page is required; detail views often need an
# object ID and must not be guessed or executed as getters.
LANDING = {
    "luci-app-banip": "admin/services/banip/overview",
    "luci-app-bandix": "admin/network/bandix/index",
    "luci-app-diskman": "admin/system/diskman/disks",
    "luci-app-dockerman": "admin/services/dockerman/overview",
    "luci-app-firewall": "admin/network/firewall/zones",
    "luci-app-mwan3": "admin/network/mwan3/globals",
    "luci-app-passwall": "admin/services/passwall/settings",
    "luci-app-quickstart": "admin/quickstart",
    "luci-app-store": "admin/store/pages",
    "luci-app-ssr-plus": "admin/services/shadowsocksr/client",
    "luci-app-ttyd": "admin/system/ttyd/config",
}
PRIORITY = (
    "luci-app-softether4-admin", "luci-app-immortal-release",
    "luci-app-advancedplus", "luci-app-gecoosac", "luci-app-turboacc", "luci-app-dockerman",
)
NOT_TESTED = {
    "luci-app-banip": "This app supplies only Save & Reload / Save & Restart. No safe save-only path; did not start or reload banIP.",
    "luci-app-firewall": "Firewall policy defaults deliberately not mutated, even as a staged change.",
    "luci-app-https-dns-proxy": "No render-independent setting audited; upstream resolvers and DNS redirection are off-limits to this fixture.",
    "luci-app-passwall": "Proxy profile and interception policies deliberately not changed.",
    "luci-app-quickstart": "Router setup and storage wizard actions deliberately not run.",
    "luci-app-ssr-plus": "Proxy profile, subscriptions and service controls deliberately not changed.",
    "luci-app-syncdial": "WAN dial/network settings deliberately not changed.",
    "luci-app-vlmcsd": "No inert settings fixture; activation, external access and service startup not exercised.",
    "luci-app-wol": "No safe fixture; actual magic packet and host changes were not tested.",
}


def manifest_packages(path):
    names = set()
    for line in path.read_text().splitlines():
        name = line.partition(" - ")[0]
        if PKG.fullmatch(name):
            names.add(name)
    if not names:
        raise RuntimeError("No luci-app packages in the artifact manifest.")
    return names


def inventory(g):
    """Read apk package-owned menu/controller files from the running image."""
    cmd = r"""printf '\n__LCI_APK_BEGIN__\n'; apk info | sed -n '/^luci-app-/p'; printf '__LCI_APK_END__\n'; for pkg in $(apk info | sed -n '/^luci-app-[a-zA-Z0-9._+-]*$/p'); do apk info -L "$pkg" | while IFS= read -r name; do name="/${name#/}"; case "$name" in /usr/share/luci/menu.d/*.json|/usr/lib/lua/luci/controller/*.lua) if [ -f "$name" ]; then printf '__LCI_FILE__\t%s\t%s\t' "$pkg" "$name"; base64 "$name" | tr -d '\n'; printf '\n'; fi;; esac; done; done"""
    output = g.command(cmd, timeout=150)
    match = re.search(r"^__LCI_APK_BEGIN__\n(.*?)^__LCI_APK_END__$", output, re.M | re.S)
    if not match:
        raise RuntimeError("Cannot parse guest APK inventory.")
    packages = set(x for x in match[1].splitlines() if PKG.fullmatch(x))
    files = {p: [] for p in packages}
    for line in output.splitlines():
        if not line.startswith("__LCI_FILE__\t"):
            continue
        _, pkg, path, blob = line.split("\t", 3)
        if pkg in files and METADATA.fullmatch(path):
            files[pkg].append((path, base64.b64decode(blob, validate=True).decode("utf-8")))
    return packages, files


def find_routes(files):
    """Only ordinary GET view/CBI/template/form routes, never arbitrary RPC actions."""
    routes = set()
    for path, data in files:
        if path.endswith(".json"):
            obj = json.loads(data)
            for route, entry in obj.items():
                if not isinstance(entry, dict):
                    continue
                action = entry.get("action", {})
                if isinstance(action, dict) and action.get("type") in SAFE_ACTIONS and safe_route(route):
                    routes.add(route)
        else:
            for m in re.finditer(r"""\bentry\s*\(\s*\{([^}]+)\}\s*,\s*(?:view|cbi|template|form)\s*\(""", data, re.S):
                tokens = [v.strip() for v in m[1].split(",")]
                names = []
                for token in tokens:
                    field = re.fullmatch(r"""(['"])([a-zA-Z0-9_.-]+)\1""", token)
                    if field:
                        names.append(field[2])
                    elif path.endswith("/passwall.lua") and token == "appname":
                        names.append("passwall")
                    else:
                        break
                if len(names) == len(tokens) and safe_route(route := "/".join(names)):
                    routes.add(route)
    return sorted(routes, key=lambda x: (x.count("/"), x))


def safe_route(route):
    return ROUTE.fullmatch(route) and not re.search(
        r"(?:^|/)(?:logout|reload|restart|disable|enable|reset|delete|apply|start|stop|"
        r"reboot|flash|download|upload|install|remove|exec|customrun|prune|clear)(?:/|$)", route,
        re.I,
    )


def seed_login(g):
    """Synthetic root credential only on a disposable, network-restricted disk."""
    password = secrets.token_urlsafe(24)
    shadow_hash = subprocess.run(
        ["openssl", "passwd", "-6", "-stdin"], input=password + "\n", text=True,
        stdout=subprocess.PIPE, check=True,
    ).stdout.strip()
    if not re.fullmatch(r"\$6\$[./a-zA-Z0-9]+\$[./a-zA-Z0-9]+", shadow_hash):
        raise RuntimeError("Could not create synthetic credential.")
    g.command("sed -i " + shlex.quote(f"s!^root:[^:]*:!root:{shadow_hash}:!") + " /etc/shadow")
    return password


def login(page, origin, password):
    for i in range(25):
        try:
            page.goto(origin + PREFIX, wait_until="domcontentloaded", timeout=4000)
            page.locator('input[name="luci_username"]').first.wait_for(timeout=2500)
            break
        except Exception:
            if i == 24:
                raise RuntimeError("LuCI login page never became reachable.")
            time.sleep(1)
    page.locator('input[name="luci_username"]').first.fill("root")
    passwd = page.locator('input[name="luci_password"]').first
    passwd.fill(password)
    passwd.press("Enter")
    passwd.wait_for(state="detached", timeout=30000)
    if not any(c["name"].startswith("sysauth") for c in page.context.cookies()):
        raise RuntimeError("No LuCI session cookie after the login.")


class CheckedApplyTrace:
    """Observe only the browser's own checked transaction, not a second RPC.

    During rollback-protected apply an on-disk value is tentative until
    confirmation. For the installed ucode controller, confirm=204 is NO_DATA,
    despite LuCI treating it as success for its UI. Require exact HTTP 200.
    """
    def __init__(self, page, origin):
        self.page, self.origin = page, origin
        self.responses = []
        self.checked_at = None
        self.confirmed = False
        self.unchecked = False

    def response(self, response):
        if response.request.method != "POST" or not response.url.startswith(self.origin + PREFIX + "admin/uci/"):
            return
        path = urlsplit(response.url).path.rsplit("/", 1)[-1]
        if path not in ("apply_rollback", "apply_unchecked", "confirm"):
            return
        status = response.status
        if len(self.responses) < 24:
            self.responses.append([path, status])
        if path == "apply_rollback" and status == 200:
            self.checked_at = self.checked_at or time.monotonic()
        if path == "apply_unchecked":
            self.unchecked = True
        if path == "confirm" and status == 200 and self.checked_at is not None:
            self.confirmed = True

    def wait(self):
        initial_deadline = time.monotonic() + 23
        while True:
            if self.unchecked:
                raise RuntimeError("Unexpected unchecked apply. Checked transaction not proven.")
            if self.confirmed:
                return
            # The candidate's checked rollback is 90 seconds. If apply was
            # accepted but confirmation never succeeds, let its rollback
            # window expire rather than poisoning the next app's transaction.
            deadline = self.checked_at + 96 if self.checked_at is not None else initial_deadline
            if time.monotonic() >= deadline or (
                self.checked_at is None and any(k == "apply_rollback" and v != 200 for k, v in self.responses)
            ):
                raise RuntimeError("Checked apply was not confirmed; HTTP evidence=" + str(self.responses[:8]))
            # Sync Playwright dispatches route/response callbacks during its
            # own calls, not during host sleeps or blocking serial commands.
            self.page.wait_for_timeout(350)


class BrowserChecks:
    def __init__(self, context, origin, g, session_factory=None, blocked=None):
        self.g, self.origin, self.context = g, origin, context
        self.session_factory = session_factory
        self.blocked = blocked if blocked is not None else set()

    def quickstart_ready(self):
        # Installed controller redirects to Status while the daemon is absent.
        # Diagnose startup rather than counting the generic Status page or
        # starting a service that the candidate itself did not start.
        out = self.g.command(
            r'i=0; until pidof quickstart >/dev/null && [ -S /var/run/quickstart/local.sock ]; do '
            r'i=$((i+1)); [ "$i" -lt 35 ] || break; sleep 1; done; '
            r'if [ "$i" -lt 35 ]; then echo __LCI_QUICKSTART__running; else echo __LCI_QUICKSTART__absent; fi',
            timeout=45,
        )
        running = "__LCI_QUICKSTART__running" in out.splitlines()
        if not running:
            self.g.command(r'/etc/init.d/quickstart enabled && echo CI_QS_ENABLED || echo CI_QS_DISABLED', timeout=10)
            self.g.command(r'test -S /var/run/quickstart/local.sock && echo CI_QS_SOCKET || echo CI_QS_NO_SOCKET', timeout=10)
            self.g.command("ubus call service list '{\"name\":\"quickstart\"}'", timeout=10)
            self.g.command(r"command -v pgrep; pgrep -l -f '[q]uickstart' || :; "
                           r"pidof quickstart || :; logread -e quickstart | tail -n 8", timeout=10)
            self.g.command(r"curl -sS -o /dev/null --max-time 3 --unix-socket /var/run/quickstart/local.sock "
                           r"-w 'CI_QS_LOCAL_HTTP=%{http_code}\n' http://localhost/ || :", timeout=10)
        return running

    def open(self, page, route):
        errors, broken = [], []
        self.blocked.clear()
        def on_error(exc):
            errors.append(str(exc)[:240])
        def on_response(r):
            path = urlsplit(r.url).path
            if r.status >= 400 and (r.request.resource_type == "document" or
                                    path.startswith("/luci-static/resources/") or
                                    path in ("/ubus", "/cgi-bin/luci/admin/ubus")):
                broken.append(f"{r.status} {path}"[:240])
        page.on("pageerror", on_error)
        page.on("response", on_response)
        try:
            target = self.origin + PREFIX + route
            resp = page.goto(target, wait_until="domcontentloaded", timeout=19000)
            if resp is None:
                # The app may have navigated to this document itself after
                # Save & Apply. Force a new document request and still
                # require a real authenticated 200 and rendered app.
                resp = page.goto(target + "?ci_reopen=" + secrets.token_hex(4),
                                 wait_until="domcontentloaded", timeout=19000)
            if not resp or resp.status != 200:
                return {"status": "FAIL", "reason": f"Page HTTP status {resp.status if resp else 'none'}"}
            if page.locator('input[name="luci_password"]').count():
                return {"status": "FAIL", "reason": "Returned login instead of the authenticated app."}
            expected_path = (PREFIX + route).rstrip("/")
            actual_path = urlsplit(page.url).path.rstrip("/")
            if actual_path != expected_path and not actual_path.startswith(expected_path + "/"):
                detail = ""
                if route == "admin/quickstart" and actual_path == PREFIX + "admin/status":
                    detail = " This is the built-in fallback; the Quickstart view was not loaded."
                return {"status": "FAIL", "reason": "Redirected outside the app (" + actual_path[:180] + ")." + detail}
            content = page.locator("#view, #maincontent, main, #maincontent-system").first
            content.wait_for(state="visible", timeout=11000)
            page.wait_for_function("""() => {
                const app = document.querySelector('#view');
                if (!app) return true;
                const txt = (app.innerText || '').trim();
                return txt.length > 0 &&
                    !(txt.length < 100 && /Loading view|Please wait|正在加载|载入中/i.test(txt));
            }""", timeout=14000)
            if re.search(r"(?:^|\n)(?:TypeError|ReferenceError|SyntaxError|Unable to load view|Error while loading view|No page is registered)", content.inner_text(), re.I):
                return {"status": "FAIL", "reason": "LuCI rendered an app error instead of the view."}
            # Catch immediate loader failures without waiting for infinitely polling pages.
            page.wait_for_timeout(225)
            if errors or broken:
                return {"status": "FAIL", "reason": "; ".join((errors + broken)[:4]),
                        "blocked_origins": sorted(self.blocked)[:8]}
            return {"status": "PASS", "reason": "Authenticated route rendered; no observed loader errors."}
        except Exception as exc:
            return {
                "status": "FAIL",
                "reason": "; ".join((errors + broken)[:4]) or type(exc).__name__ + ": page did not finish rendering.",
                "blocked_origins": sorted(self.blocked)[:8],
            }
        finally:
            page.remove_listener("pageerror", on_error)
            page.remove_listener("response", on_response)

    def fixture_value(self, config, section, option):
        raw = "lci_ci_" + secrets.token_hex(4)
        fld = shlex.quote(f"{raw}.{section}.{option}")
        # Both file path and basename are private to the disposable read.
        # UCI -P does not, by itself, suppress the global default delta path.
        cmd = (
            f'dir="$(mktemp -d /tmp/luci-readback.XXXXXX)" || exit 1; '
            f'trap \'rm -f "$dir/{raw}"; rmdir "$dir"\' EXIT; '
            f'test ! -e /tmp/.uci/{raw} && cp -p /etc/config/{config} "$dir/{raw}" || exit 1; '
            f'printf "\\n__LCI_VALUE__%s\\n" "$(uci -q -c "$dir" -P "$dir" get {fld} || true)"; '
        )
        out = self.g.command(cmd)
        m = re.search(r"^__LCI_VALUE__(.*)$", out, re.M)
        if not m:
            raise RuntimeError("Failed to parse committed sample setting.")
        return m[1]

    def service_enabled(self):
        output = self.g.command(r"printf '\n'; if /etc/init.d/softethervpnserver enabled; then echo __LCI_ENABLED__yes; else echo __LCI_ENABLED__no; fi")
        return "__LCI_ENABLED__yes" in output.splitlines()

    def softether(self, page):
        if self.service_enabled():
            return {"status": "NOT TESTED", "reason": "Fresh SoftEther fixture was unexpectedly enabled before the test."}
        try:
            page.get_by_role("button", name="设为开机启动", exact=True).click(timeout=6000)
            page.get_by_text("已更新服务状态。", exact=True).wait_for(timeout=10000)
            if not self.service_enabled():
                raise RuntimeError("Autostart did not persist in init state.")
            page.reload(wait_until="domcontentloaded")
            page.get_by_text(re.compile(r"开机启动：是")).first.wait_for(timeout=10000)
            page.get_by_role("button", name="取消开机启动", exact=True).click(timeout=6000)
            page.get_by_text("已更新服务状态。", exact=True).wait_for(timeout=10000)
            if self.service_enabled():
                raise RuntimeError("Could not restore fixture autostart.")
            return {"status": "PASS", "mode": "committed", "field": "autostart",
                    "reason": "Set from actual LuCI, checked init state after reload, restored off; did not start VPN."}
        finally:
            self.g.command("/etc/init.d/softethervpnserver disable", timeout=10)

    def form(self, page, case, evidence):
        route, config, section, option, typ, mode = case[:6]
        sample, guard = case[6:] if len(case) > 6 else (None, None)
        if config == "gecoosac":
            guard = (section, "enabled", "0")
        if guard is not None and self.fixture_value(config, guard[0], guard[1]) != guard[2]:
            return {"status": "NOT TESTED", "reason": "Required safe, disabled fixture state was not observed."}
        before = self.fixture_value(config, section, option)
        oldfile = f"/tmp/luci-fixture-original-{config}"
        path = f"/etc/config/{config}"
        self.g.command(f"cp -p {path} {oldfile}", timeout=10)
        evidence["field"] = f"{config}.{option}"
        field_selector = ",".join(
            f'[{attr}^="{prefix}cbid.{config}."][{attr}$=".{option}"]'
            for attr, prefix in (("id", ""), ("id", "widget."), ("data-widget-id", "widget."))
        )
        tag = 'input[type="checkbox"]' if typ == 'flag' else 'input:not([type="hidden"]):not([type="password"])'
        def reveal_tab(x):
            if x.is_visible():
                return
            # A page may have several "advanced" tabs; target the tab menu
            # immediately before this field's own pane group (LuCI ui.tabs).
            pane = x.locator("xpath=ancestor::*[@data-tab and @data-tab-title][1]")
            if not pane.count():
                return
            tab = pane.get_attribute("data-tab", timeout=2500)
            if tab and re.fullmatch(r"[a-zA-Z0-9_-]+", tab):
                link = pane.locator("xpath=../preceding-sibling::ul[1]").locator(f'li[data-tab="{tab}"] a').first
                if link.count():
                    link.click(timeout=3500)

        def field():
            selector = f"{tag}:is({field_selector}), :is({field_selector}) {tag}"
            if config == "arpbind":
                # Depending on host hints, form.Value creates a Combobox.
                # Its custom-entry textbox is hidden until the menu opens,
                # and is not the field's current value.
                selector = f".cbi-dropdown:is({field_selector}), input.cbi-input-text:is({field_selector})"
            x = page.locator(selector).first
            x.wait_for(state="attached", timeout=8000)
            reveal_tab(x)
            x.wait_for(state="visible", timeout=5000)
            return x

        def is_arp_combo(x):
            return config == "arpbind" and x.evaluate("el => el.classList.contains('cbi-dropdown')")

        def inspect():
            x = field()
            if is_arp_combo(x):
                return x.evaluate("el => el.value || ''")
            return ("1" if x.is_checked() else "0") if typ == "flag" else x.input_value()

        def set_field(value):
            x = field()
            if is_arp_combo(x):
                x.locator(":scope > span.open").click(timeout=4500)
                # LuCI keeps an invisible original as well as the displayed
                # clone after expanding its dropdown. Interact only with the display.
                custom = x.locator("input.create-item-input:visible")
                # Ambiguous or absent custom inputs should fail with a
                # specific diagnostic instead of a generic Playwright Error.
                if custom.count() != 1:
                    raise RuntimeError(f"ARP address dropdown has {custom.count()} custom inputs.")
                custom.fill(value, timeout=4500)
                custom.press("Enter", timeout=4500)
                if x.evaluate("el => el.value || ''") != value:
                    raise RuntimeError("Combobox did not accept the synthetic address.")
            elif typ == "flag":
                x.set_checked(value == "1")
            else:
                x.fill(value)
                x.press("Tab")
        def validation_summary():
            return page.evaluate("""() => Array.from(document.querySelectorAll(
                '.cbi-input-invalid, .cbi-value-error, .cbi-section-error, .modal .alert-message.error'))
                .filter(x => x.getClientRects().length)
                .slice(0, 5).map(x => [x.id, x.getAttribute('data-tooltip'),
                                     x.getAttribute('title')].filter(Boolean).join(': ').slice(0, 140))""")

        def save(phase):
            trace = CheckedApplyTrace(page, self.origin) if mode == "commit" else None
            if trace:
                evidence[phase + "_apply_http"] = trace.responses
                page.on("response", trace.response)
            try:
                if mode == "commit" and config == "argon":
                    name = re.compile(r"^(Save current settings|保存当前设置|保存目前設定)$", re.I)
                    control = page.get_by_role("button", name=name).first
                elif mode == "commit":
                    # LuCI's checked primary action is a DIV UIComboButton.
                    # Click its UL label, never the span.open / unchecked branch.
                    combo = page.locator(".cbi-page-actions .cbi-dropdown.cbi-button-apply:not([open]):not([disabled]) > ul").first
                    if combo.count() and combo.is_visible():
                        control = combo
                    else:
                        control = page.locator(
                            ".cbi-page-actions input.cbi-button-apply:not([disabled]), "
                            ".cbi-page-actions button.cbi-button-apply:not([disabled])"
                        ).first
                else:
                    control = page.get_by_role("button", name=re.compile(r"^\s*(Save|保存|儲存)\s*$", re.I)).first
                control.click(timeout=8000)
                # If the modern Save handler is still working, do not
                # interrupt its RPCs by loading a new tab/document yet.
                if trace:
                    trace.wait()
                else:
                    page.wait_for_function("""() => !document.querySelector(
                        '.cbi-page-actions .cbi-button-save.spinning')""", timeout=12000)
                page.wait_for_timeout(450)
            except Exception as exc:
                try:
                    detail = " ".join(validation_summary())
                except Exception:
                    detail = ""
                reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                raise RuntimeError("Save control or completion failed: " + reason + ("; " + detail if detail else "")) from exc
            finally:
                if trace:
                    page.remove_listener("response", trace.response)

        def committed(value, what, equivalents=()):
            for _ in range(8):
                page.wait_for_timeout(350)
                active = self.fixture_value(config, section, option)
                if active == value or active in equivalents:
                    return active
            raise RuntimeError(what + ": no expected durable value after confirmed apply; validation=" + str(validation_summary()))

        def reopen(value, what):
            opened = self.open(page, route)
            if opened["status"] != "PASS":
                raise RuntimeError(what + ": reopen failed: " + opened["reason"])
            found = inspect()
            if found != value:
                message = what + ": value did not survive reopening"
                errs = validation_summary()
                if errs:
                    message += "; validation=" + str(errs)
                raise RuntimeError(message)

        try:
            evidence["phase"] = "prepare sample"
            if config == "arpbind":
                # The factory row lacks required IP, MAC and interface. Seed a
                # disabled inert template on the disposable guest only. This
                # feeds the form, not the pass criterion; test changes IP in UI.
                self.g.command(
                    r"uci -q set 'arpbind.@arpbind[0].enabled=0' && uci -q set 'arpbind.@arpbind[0].ipaddr=192.0.2.80' "
                    r"&& uci -q set 'arpbind.@arpbind[0].macaddr=02:00:00:52:99:80' "
                    r"&& uci -q set 'arpbind.@arpbind[0].ifname=br-lan' && uci -q commit arpbind"
                )
                if self.open(page, route)["status"] != "PASS":
                    raise RuntimeError("Could not open ARP form after seeding disabled test rule.")
            evidence["phase"] = "locate original field"
            original = inspect()
            if config == "turboacc" and original != "0":
                return {"status": "NOT TESTED", "reason": "TurboACC is not disabled in this fixture."}
            if typ == "flag":
                value = "0" if original == "1" else "1"
            else:
                value = next(x for x in (sample or ("-ww", "-w")) if x != original)
            evidence["phase"] = "edit sample"
            set_field(value)
            evidence["phase"] = "save changed value"
            save("changed")
            if mode == "commit":
                evidence["phase"] = "read confirmed changed value"
                committed(value, "Changed value")
                evidence["changed_readback"] = True
            evidence["phase"] = "reopen changed value"
            reopen(value, "Changed value")
            evidence["changed_reopened"] = True
            evidence["phase"] = "edit restoration"
            set_field(original)
            evidence["phase"] = "save restoration"
            save("restored")
            if mode == "commit":
                evidence["phase"] = "read confirmed restored value"
                # Exact shipped form flags in these cases use optional/default
                # 0; their GUI removes that option when turned back off. Accept
                # absence ONLY with subsequent visible reopened default 0, and
                # restore the original file bytes in finally regardless.
                flag_default = (option == "verbose" and config in ("adguardhome", "udpxy")) or (
                    config == "upnpd" and option == "log_output")
                equivalents = ("",) if before == original == "0" and flag_default else ()
                # Shipped Lucky GUI uses 60 as the delay default and may
                # explicitly serialize it when the original UCI key was omitted.
                if config == "lucky" and option == "delay" and before == "" and original == "60":
                    equivalents = ("60",)
                restored = committed(before, "Restoration", equivalents=equivalents)
                evidence["restored_readback"] = "equivalent form default" if restored != before else "exact sample value"
            evidence["phase"] = "reopen restored value"
            reopen(original, "Restoration")
            evidence["phase"] = "verified"
            return {"status": "PASS", "mode": mode, "field": f"{config}.{option}",
                    "reason": "Checked GUI Save & Apply + browser confirm, independent UCI readback and reopen (both directions)." if mode == "commit" else
                    "GUI Save, reopened staged value and restored; not Apply or persistent reboot."}
        finally:
            self.g.command(f"uci -q revert {config} || true; cp -p {oldfile} {path} && cmp -s {oldfile} {path} && rm -f {oldfile}", timeout=10)
            evidence["isolated_config_bytes_restored"] = True

    def run(self, expected, actual, files, result):
        ordered = sorted(expected | actual, key=lambda p: (PRIORITY.index(p) if p in PRIORITY else 100, p))
        # Open pages before any mutation. Use a new tab for each app page so
        # a previous app's polling cannot make the next result fail.
        for pkg in ordered:
            out = {"package": pkg, "installed": pkg in actual, "pages": []}
            result["apps"].append(out)
            if pkg not in actual:
                out["open"] = {"status": "FAIL", "reason": "Manifest package is missing from the booted guest."}
            else:
                candidates = find_routes(files[pkg])
                out["owned_route_candidates"] = candidates
                routes = [LANDING[pkg]] if pkg in LANDING else candidates[:1]
                if not routes:
                    out["open"] = {"status": "NOT TESTED", "reason": "No safe statically discoverable app route: manual check required."}
                else:
                    for route in routes:
                        p = self.context.new_page()
                        try:
                            readiness = {"quickstart_running": self.quickstart_ready()} if route == "admin/quickstart" else {}
                            out["pages"].append({"route": route, **self.open(p, route), **readiness})
                        finally:
                            p.close()
                    failed = [p for p in out["pages"] if p["status"] != "PASS"]
                    out["open"] = {"status": "FAIL" if failed else "PASS",
                                   "reason": f"{len(out['pages']) - len(failed)}/{len(out['pages'])} visible route checks passed."}
            out["save"] = {"status": "NOT TESTED", "reason": NOT_TESTED.get(pkg, "No audited safe per-app setting fixture for this app.")}
            print(f"{pkg}: open={out['open']['status']}", flush=True)

        for out in result["apps"]:
            pkg = out["package"]
            if not out["installed"]:
                continue
            if pkg in NO_SETTING_FORM and out["open"]["status"] == "PASS":
                out["save"] = {"status": "NOT APPLICABLE", "reason": NO_SETTING_FORM[pkg]}
            if pkg not in CASES and pkg != "luci-app-softether4-admin":
                continue
            route = CASES[pkg][0] if pkg in CASES else "admin/services/softether4-admin"
            app_context = self.session_factory() if self.session_factory else self.context
            p = app_context.new_page()
            trace_evidence = {}
            try:
                opened = self.open(p, route)
                if opened["status"] != "PASS":
                    out["save"] = {"status": "NOT TESTED", "reason": "Settings page failed to open: " + opened["reason"]}
                    continue
                out["save"] = self.form(p, CASES[pkg], trace_evidence) if pkg in CASES else self.softether(p)
            except Exception as exc:
                phase = trace_evidence.get("phase", "setup")
                detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                out["save"] = {
                    "status": "FAIL",
                    "reason": (phase + ": " + detail)[:350],
                }
                if trace_evidence.get("field"):
                    out["save"]["field"] = trace_evidence["field"]
            finally:
                if trace_evidence:
                    out["save"]["evidence"] = trace_evidence
                p.close()
                if app_context is not self.context:
                    app_context.close()
            print(f"{pkg}: save={out['save']['status']}", flush=True)


def main(args, result):
    from playwright.sync_api import sync_playwright
    from x86_uefi_upgrade import Guest, ovmf
    expected = manifest_packages(args.manifest)
    result["manifest_sha256"] = hashlib.sha256(args.manifest.read_bytes()).hexdigest()
    result["image_sha256"] = Path("vm/candidate.sha256").read_text().strip()
    code, vars_template = ovmf()
    shutil.copyfile(vars_template, Path("vm/vars.fd"))
    g = Guest("luci-browser", code, False, disk="fresh.img", luci_port=args.port)
    try:
        g.boot()
        g.command(r"""test "$(uci -q get network.lan.ipaddr)" = 192.168.99.1 && test "$(uci -q get firewall.@zone[1].input)" = REJECT""")
        actual, files = inventory(g)
        result["manifest_only"] = sorted(expected - actual)
        result["runtime_only"] = sorted(actual - expected)
        result["installed_luci_app_count"] = len(actual)
        # Allow stock first boot to complete before the first LuCI request:
        # the Quickstart controller registers its route based on the daemon.
        ready = g.command(
            r'i=0; until pgrep quickstart >/dev/null && [ -S /var/run/quickstart/local.sock ]; do '
            r'i=$((i+1)); [ "$i" -lt 45 ] || break; sleep 1; done; '
            r'if [ "$i" -lt 45 ]; then echo CI_QS_BEFORE_AUTH=1; else echo CI_QS_BEFORE_AUTH=0; fi',
            timeout=55)
        result["quickstart_ready_before_first_http"] = "CI_QS_BEFORE_AUTH=1" in ready.splitlines()
        password = seed_login(g)
        origin = f"http://127.0.0.1:{args.port}"
        with sync_playwright() as p, socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reject_proxy:
            reject_proxy.bind(("127.0.0.1", 0))
            proxy_port = reject_proxy.getsockname()[1]
            options = {"headless": True, "args": [
                "--disable-background-networking", "--disable-quic",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                f"--proxy-server=http://127.0.0.1:{proxy_port}",
                f"--proxy-bypass-list=<-loopback>;127.0.0.1:{args.port}",
            ]}
            if args.chromium_path:
                options["executable_path"] = args.chromium_path
            browser = p.chromium.launch(**options)
            blocked = set()
            def http_filter(r):
                if r.request.url.startswith(origin + "/"):
                    return r.continue_()
                u = urlsplit(r.request.url)
                # Never record query strings, tokens, or partner paths.
                if u.hostname:
                    blocked.add(u.scheme + "://" + u.hostname)
                return r.abort()
            local_ws = f"ws://127.0.0.1:{args.port}/"
            def create_session():
                c = browser.new_context(service_workers="block", viewport={"width": 1366, "height": 960})
                c.route("**/*", http_filter)
                c.route_web_socket("**/*", lambda ws: ws.connect_to_server() if ws.url.startswith(local_ws) else ws.close())
                p0 = c.new_page()
                login(p0, origin, password)
                p0.close()
                return c
            context = create_session()
            result["authenticated_desktop_browser"] = "Chromium 1366x960"
            BrowserChecks(context, origin, g, create_session, blocked).run(expected, actual, files, result)
            browser.close()
    finally:
        g.close()


def write_result(result):
    REPORT.mkdir(exist_ok=True)
    (REPORT / "luci-browser.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    rows = [
        "## LuCI runtime acceptance (isolated QEMU)", "",
        "OPEN is separate from SAVE. PASS (staged) means GUI Save/reopen, not committed configuration.",
        "PASS (committed) refers to the stated single fixture only. Unexercised operations, connectivity, and services are not certified.",
        "", "| APK | Open | Save | Evidence |", "|---|---:|---:|---|",
    ]
    for item in result["apps"]:
        a, b = item.get("open", {}), item.get("save", {})
        open_reason = a.get("reason", "")
        if a.get("status") == "FAIL" and item.get("pages"):
            open_reason += " " + "; ".join(p.get("reason", "") for p in item["pages"] if p.get("status") == "FAIL")
        reason = "; ".join((open_reason, b.get("field", ""), b.get("reason", ""))).replace("|", "/").replace("\n", " ")
        mode = " (" + b["mode"] + ")" if "mode" in b else ""
        rows.append(f"| `{item['package']}` | {a.get('status','NOT TESTED')} | {b.get('status','NOT TESTED')}{mode} | {reason} |")
    if result.get("error"):
        rows += ["", "**Harness error:** " + result["error"]]
    markdown = "\n".join(rows) + "\n"
    (REPORT / "luci-browser.md").write_text(markdown)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(markdown)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--port", type=int, default=18080, choices=range(1024, 65536), metavar="1024..65535")
    ap.add_argument("--chromium-path")
    args = ap.parse_args()
    REPORT.mkdir(exist_ok=True)
    result = {"apps": []}
    try:
        main(args, result)
        rc = int(bool(result["manifest_only"] or result["runtime_only"] or any(
            a["open"]["status"] == "FAIL" or a["save"]["status"] == "FAIL" for a in result["apps"]
        )))
    except Exception as exc:
        result["error"] = type(exc).__name__ + ": " + str(exc)[:320]
        rc = 2
    finally:
        write_result(result)
    raise SystemExit(rc)
