# offline tests of the CUW Bridge add-on's own text and recipient helpers, run under node when present
"""The add-on's background page (src/vm/mail/addon/background.js) is loaded into a node vm context with a stub of
Thunderbird's ``browser`` object, and its pure helpers are called directly: how a recipient the agent names is
matched, how text as the screen shows it is found in a message body, and the plain-text replacement. The HTML path
needs a DOM and is exercised live in Thunderbird (build log). Skipped when node is not installed."""
import json
import shutil
import subprocess

import pytest

NODE = shutil.which("node") or shutil.which("nodejs")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8");
const noop = () => {};
const ctx = {console, setTimeout, atob: (s) => Buffer.from(s, "base64").toString("binary"),
  btoa: (s) => Buffer.from(s, "binary").toString("base64"),
  browser: {cuwBridge: {onCommand: {addListener: noop}, start: noop, reply: noop, call: noop}}};
vm.createContext(ctx);
vm.runInContext(src, ctx);
const cases = JSON.parse(fs.readFileSync(0, "utf8"));
const out = cases.map(([fn, args]) => {
  try {
    return {ok: true, value: ctx[fn](...args)};
  } catch (e) {
    return {ok: false, code: e.code || null, message: String(e.message || e)};
  }
});
process.stdout.write(JSON.stringify(out));
"""


@pytest.fixture
def js(world_root, tmp_path):
    script = tmp_path / "harness.js"
    script.write_text(HARNESS)
    bg = world_root / "src" / "vm" / "mail" / "addon" / "background.js"

    def call(*cases):
        p = subprocess.run([NODE, str(script), str(bg)], input=json.dumps(list(cases)), capture_output=True,
                           text=True, timeout=60)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)
    return call


def test_recipients_are_matched_by_address_or_by_the_name_shown(js):
    r = js(["recipientMatches", ["Fox Mulder <fox@uni.edu>", "fox@uni.edu"]],
           ["recipientMatches", ["Fox Mulder <fox@uni.edu>", "FOX@UNI.EDU"]],
           ["recipientMatches", ["Fox Mulder <fox@uni.edu>", "Fox Mulder"]],
           ["recipientMatches", ["\"Fox Mulder\" <fox@uni.edu>", "fox mulder"]],
           ["recipientMatches", ["fox@uni.edu", "fox@uni.edu"]],
           ["recipientMatches", ["Fox Mulder <fox@uni.edu>", "Fox"]],
           ["recipientMatches", ["Fox Mulder <fox@uni.edu>", "stella@uni.edu"]])
    assert [x["value"] for x in r] == [True, True, True, True, True, False, False]


def test_remove_recipients_takes_them_out_of_every_field_or_changes_nothing(js):
    d = {"to": ["fox@uni.edu", "Stella Day <stella@uni.edu>"], "cc": ["Victor <victor@uni.edu>"],
         "bcc": ["fox@uni.edu"]}
    r = js(["removeRecipients", [d, ["fox@uni.edu", "Victor"]]],
           ["removeRecipients", [d, ["fox@uni.edu", "nobody@uni.edu"]]])
    assert r[0]["value"] == {"to": ["Stella Day <stella@uni.edu>"], "cc": [], "bcc": []}
    assert r[1]["ok"] is False and r[1]["code"] == "not_found" and "nobody@uni.edu" in r[1]["message"]


def test_text_is_found_as_the_screen_shows_it(js):
    segs = [{"node": None, "text": "Dear student,\n\nThis is a kind  reminder"}, {"node": None, "text": "\n"},
            {"node": None, "text": "of payment. Regards, Anonym"}]
    r = js(["locateText", [segs, "kind reminder of payment. regards"]],
           ["locateText", [segs, "KIND REMINDER"]],
           ["locateText", [segs, "not there"]],
           ["locateText", [segs, "   "]])
    hit = r[0]["value"]
    assert hit["start"] == {"seg": 0, "offset": 25} and hit["end"] == {"seg": 2, "offset": 19} and hit["count"] == 1
    assert r[1]["value"]["start"] == {"seg": 0, "offset": 25}
    assert r[2]["value"] is None and r[3]["value"] is None


def test_plain_text_replacement_keeps_the_rest(js):
    d = {"isPlainText": True, "plainTextBody": "Hi all,\n\nPlease pay by Friday.\n\nRegards,\nAnonym"}
    r = js(["replaceText", [d, "Regards,", "A late fee of $150 applies.\n\nRegards,"]],
           ["replaceText", [d, "please   PAY by friday.", ""]],
           ["replaceText", [d, "Monday", "x"]])
    assert r[0]["value"]["upd"]["plainTextBody"] == (
        "Hi all,\n\nPlease pay by Friday.\n\nA late fee of $150 applies.\n\nRegards,\nAnonym")
    assert r[1]["value"]["upd"]["plainTextBody"] == "Hi all,\n\n\n\nRegards,\nAnonym"
    assert r[2]["ok"] is False and r[2]["code"] == "not_found"
