"""EMBER launcher: the setup steps after Welcome.

    Age -> Country -> Time zone -> Wi-Fi -> (system download, then the dashboard)

Age: only the age group is kept (under 13 / 13-17 / 18+), never the birthday.
Under-13s get no data-collecting features (no internet location lookup, no
accounts or sign-ins, no Developer mode), and under-18s get high-privacy
defaults, as the UK Children's Code and the US COPPA rule expect.

The answers live in ~/.local/share/ember/profile.json. A console set up before
this existed is asked the age and country questions once.
"""
import json
import os
import time

AGE_TEXT = ["So EMBER can protect younger players' privacy.",
            "EMBER keeps only your age group, never your birthday."]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
ZONEINFO = "/usr/share/zoneinfo"


def profile_path():
    return os.path.join(os.path.expanduser("~"), ".local/share/ember/profile.json")


def load_profile():
    try:
        return json.load(open(profile_path()))
    except (OSError, ValueError):
        return {}


def save_profile(p):
    path = profile_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(p, f)
    os.replace(path + ".tmp", path)


# Everyday names where the time zone data's official ones read oddly.
NAMES = {"GB": "United Kingdom", "US": "United States", "KR": "South Korea", "KP": "North Korea",
         "RU": "Russia", "VN": "Vietnam", "LA": "Laos", "SY": "Syria", "IR": "Iran", "BO": "Bolivia",
         "VE": "Venezuela", "TZ": "Tanzania", "MD": "Moldova", "CZ": "Czechia", "TW": "Taiwan",
         "PS": "Palestine", "VA": "Vatican City", "CD": "Congo (Democratic Republic)", "CG": "Congo (Republic)"}


def countries():
    """[(name, code)] from the system's time zone data, sorted by name."""
    out = []
    try:
        for line in open(os.path.join(ZONEINFO, "iso3166.tab"), encoding="utf-8"):
            if line.startswith("#") or "\t" not in line:
                continue
            code, name = line.rstrip("\n").split("\t", 1)
            out.append((NAMES.get(code, name), code))
    except OSError:
        out = [("United Kingdom", "GB")]
    return sorted(out)


def zones_for(code):
    """[(label, zone)] for a country, from zone.tab (one main zone per line)."""
    out = []
    try:
        for line in open(os.path.join(ZONEINFO, "zone.tab"), encoding="utf-8"):
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 3 and parts[0] == code:
                city = parts[2].split("/")[-1].replace("_", " ")
                label = f"{city} ({parts[3]})" if len(parts) > 3 and parts[3] else city
                out.append((label, parts[2]))
    except OSError:
        pass
    return out


def age_group(year, month):
    now = time.localtime()
    age = now.tm_year - year - (1 if now.tm_mon < month else 0)
    return "under13" if age < 13 else ("13to17" if age < 18 else "adult")


class OobeMixin:
    # --------------------------------------------------------------- state ----
    @property
    def profile(self):
        if not hasattr(self, "_profile"):
            self._profile = load_profile()
        return self._profile

    def is_child(self):
        """Under 13 (or not asked yet): no data-collecting features."""
        return self.profile.get("age_group", "under13") == "under13"

    def is_minor(self):
        return self.profile.get("age_group", "under13") != "adult"

    def profile_needed(self):
        return not (self.profile.get("age_group") and self.profile.get("country"))

    # --------------------------------------------------------------- steps ----
    def start_oobe(self, then):
        """The setup questions; then(): what comes after (e.g. the system download)."""
        self.oobe_then = then
        self.oobe = {}
        self.setup = {"title": "Setting up EMBER", "sub": "", "pct": None, "oobe": True}
        self.oobe_age_year()

    def oobe_step(self, n, title):
        self.setup.update(title="Setting up EMBER", sub=f"Step {n} of 4  ·  {title}")

    def oobe_age_year(self):
        self.oobe_step(1, "Age")
        this_year = time.localtime().tm_year
        years = [(str(y), y, "") for y in range(this_year, this_year - 101, -1)]
        self.open_list("What year were you born?", years, self.oobe_age_month, sel=0,
                       lines=AGE_TEXT, locked=True)

    def oobe_age_month(self, year):
        self.oobe["year"] = year
        months = [(name, i + 1, "") for i, name in enumerate(MONTHS)]
        self.open_list("And the month?", months, self.oobe_age_done, sel=0,
                       on_back=self.oobe_age_year, lines=AGE_TEXT, locked=True)

    def oobe_age_done(self, month):
        self.oobe["age_group"] = age_group(self.oobe.pop("year"), month)
        self.oobe_country()

    def oobe_country(self):
        self.oobe_step(2, "Country")
        items = [(name, code, "") for name, code in countries()]
        guess = self.profile.get("country") or "GB"
        sel = next((i for i, it in enumerate(items) if it[1] == guess), 0)
        self.open_list("Where do you live?", items, self.oobe_country_done, sel=sel, on_back=self.oobe_age_year,
                       lines=["Sets the time zone and the Wi-Fi radio rules for your country.",
                              "X / Y: jump to the next / previous letter."], locked=True, letters=True)

    def oobe_country_done(self, code):
        self.oobe["country"] = code
        from system import sudo
        self.run_task(sudo("/usr/local/sbin/ember-time", "country", code))
        zones = zones_for(code)
        if len(zones) == 1:
            self.oobe_zone_done(zones[0][1])
        elif zones:
            self.oobe_step(3, "Time zone")
            items = [(label, zone, "") for label, zone in zones]
            self.open_list("Which time zone?", items, self.oobe_zone_done, sel=0,
                           on_back=self.oobe_country, locked=True)
        else:
            self.oobe_zone_done(None)

    def oobe_zone_done(self, zone):
        if zone:
            from system import sudo

            def done(rc, lines):
                time.tzset()
                self.dirty = True
            self.run_task(sudo("/usr/local/sbin/ember-time", "set", zone), on_done=done)
        self.oobe["zone"] = zone
        p = dict(self.profile)
        p.update(age_group=self.oobe["age_group"], country=self.oobe["country"],
                 set_at=time.strftime("%Y-%m-%d"))
        save_profile(p)
        self._profile = p
        self.oobe_network()

    def oobe_network(self):
        self.oobe_step(4, "Internet")
        if getattr(self, "online", False):
            return self.oobe_finish()
        self.oobe_waiting_net = True
        self.modal = {"title": "Connect to the internet",
                      "lines": ["EMBER uses the internet for system updates and the Store.",
                                "Plug in a network cable, or choose a Wi-Fi network."],
                      "options": [("Choose Wi-Fi network", self.open_network),
                                  ("Skip for now", self.oobe_finish)],
                      "sel": 0, "wide": True, "locked": True}

    def oobe_tick(self):
        """While waiting on the Wi-Fi step: carry on once connected."""
        if getattr(self, "oobe_waiting_net", False) and getattr(self, "online", False) and \
                (self.modal is None or self.modal.get("title") == "Connect to the internet"):
            self.oobe_finish()
        elif getattr(self, "oobe_waiting_net", False) and self.modal is None:
            self.oobe_network()     # closed the Wi-Fi list without connecting: ask again

    def oobe_finish(self):
        self.oobe_waiting_net = False
        self.modal = None
        then, self.oobe_then = getattr(self, "oobe_then", None), None
        self.setup = None
        if then:
            then()
        else:
            self.build()
