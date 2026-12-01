"""
A small robots.txt reader that follows the standard (RFC 9309), like Google does.

Why not Python's urllib.robotparser? It stops reading a group of rules at the first blank line.
On anr.fr the rules are separated by blank lines, so it silently ignores most of them
(including "Disallow: /rss/"). It also ignores the * and $ wildcards used by data.iledefrance.fr.

Rules of the standard used here:
  - blank lines do not end a group of rules,
  - * matches anything, $ means "end of the URL",
  - the longest matching rule wins; on a tie, Allow wins.
"""
import re
from urllib.parse import unquote, urlsplit


def rule_to_regex(path):
    """Turn a robots.txt path like '/explore/*/download$' into a regular expression."""
    anchored = path.endswith("$")
    if anchored:
        path = path[:-1]
    body = re.escape(path).replace(r"\*", ".*")
    if anchored:
        body = body + "$"
    return re.compile("^" + body)


class RobotsRules:
    """The rules of one robots.txt file. allow_all / disallow_all are used when there is no file."""

    def __init__(self, text="", allow_all=False, disallow_all=False):
        self.allow_all = allow_all
        self.disallow_all = disallow_all
        self.groups = []          # list of (user-agents, [(is_allow, path), ...])
        agents = []
        rules = []
        last_line_was_agent = False
        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue                       # blank lines do NOT end a group
            key, value = line.split(":", 1)
            key = key.strip().lower()
            value = value.strip()
            if key == "user-agent":
                # A new group starts when a User-agent line comes after some rules
                if not last_line_was_agent and agents:
                    self.groups.append((agents, rules))
                    agents = []
                    rules = []
                agents.append(value.lower())
                last_line_was_agent = True
            elif key in ("allow", "disallow"):
                last_line_was_agent = False
                if agents and value:           # an empty "Disallow:" means allow everything
                    rules.append((key == "allow", value))
        if agents:
            self.groups.append((agents, rules))

    def rules_for(self, user_agent):
        """Rules of the group naming our robot, otherwise the rules of the '*' groups."""
        token = user_agent.lower()
        for agents, rules in self.groups:
            for agent in agents:
                if agent != "*" and agent in token:
                    return rules
        merged = []
        for agents, rules in self.groups:
            if "*" in agents:
                merged.extend(rules)
        return merged

    def can_fetch(self, user_agent, url):
        """Tell if our robot may download this URL."""
        if self.disallow_all:
            return False
        if self.allow_all:
            return True
        parts = urlsplit(url)
        target = unquote(parts.path or "/")
        if parts.query:
            target = target + "?" + parts.query
        best_length = -1
        allowed = True
        for is_allow, path in self.rules_for(user_agent):
            if rule_to_regex(path).match(target):
                if len(path) > best_length or (len(path) == best_length and is_allow):
                    best_length = len(path)
                    allowed = is_allow
        return allowed
