# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-19-7: the support bundle drops the folders of every absolute path and the secrets in every form a log
holds them: network paths, JSON, ini, environment, XML, URLs, command lines (all names here are made up)."""
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.release import support_bundle as sb  # noqa: E402

PATHS = {  # text -> what the bundle holds
    r"\\filesrv01\Clients\AcmeAero\Wing\spar.step": r"[PATH]\spar.step",
    "//filesrv01/Clients/AcmeAero/Wing/spar.step": r"[PATH]\spar.step",
    r"'\\\\filesrv01\\Clients\\AcmeAero\\spar.step'": r"'[PATH]\spar.step'",
    r"\\?\UNC\filesrv01\Clients\AcmeAero\spar.step": r"[PATH]\spar.step",
    "file://filesrv01/Clients/AcmeAero/spar.step": r"[PATH]\spar.step",
    r"\\filesrv01\Client Projects\AcmeAero\spar.step": r"[PATH]\spar.step",
    r"\\filesrv01\AcmeAero": "[PATH]",
    r"\\filesrv01\Users\bobby": r"[PATH]\[REDACTED-USER]",
    r"D:\Clients\AcmeAero\Wing\spar.step": r"[PATH]\spar.step",
    r"HOMEPATH=\Users\bobby": r"HOMEPATH=[PATH]\[REDACTED-USER]",
    r"USERPROFILE=C:\Users\bobby": r"USERPROFILE=[PATH]\[REDACTED-USER]",
    "HOME=/home/bobby": "HOME=[PATH]/[REDACTED-USER]",
    "/c/Clients/AcmeAero/spar.step": "[PATH]/spar.step",
    "/home/bobby/AcmeAero/spar.step": "[PATH]/spar.step",
}
SECRETS = (  # the text; "hunter" stands in every secret part
    'password=hunter3', 'password: "hunter two"', '{"password": "hunter2-l19", "api_key": "sk-hunter-000"}',
    r'{\"password\": \"hunter two\"}', "{'token': 'hunter two'}", "{'token': b'hunter two'}",
    "AWS_SECRET_ACCESS_KEY=hunter/abc", "MY_TOKEN_VALUE=hunter", "[mail]\nPwd = hunter",
    '<FCText Name="Password">hunter two</FCText>', '<add key="ApiKey" value="hunter two"/>',
    "https://bobby:hunter@example.invalid/x", "https://example.invalid/x?a=1&access_token=hunter&b=2",
    "Authorization: Bearer hunter", '{"Authorization": "Bearer hunter"}', "authorization=Basic hunter",
    "run.exe --password hunter -x", "argv=['run.exe', '--api-token', 'hunter two']",
    "got Bearer hunterhunterhunter back", "used sk-hunterhunter today",
    "-----BEGIN PRIVATE KEY-----\nhunterAAAA\nhunterBBBB==\n-----END PRIVATE KEY-----",
    "-----BEGIN ENCRYPTED PRIVATE KEY-----\nhunterAAAA\n",
    "USERNAME=hunter", '"COMPUTERNAME": "hunter"', "user_name: hunter", "USERDOMAIN=hunter",
)
INNOCENT = (
    "recomputed 12 faces in 0.4s", "see https://example.invalid/home/page/index.html", "1/2/3 and/or/both 10 // 3",
    "[FoamCAD] Pull: Face3 (12.5 mm) // done", "BearerPlate added", "File \"[PATH]\\x.py\", line 3: ok",
    "http://localhost:8931/mcp", "ratio 3:4, a:b, scale 1/50", "the user picked Face2", "keyboard shortcut Ctrl+K",
)


def cleaned(text):
    paths, _count = sb.redact_paths(text.encode("utf-8"))
    return sb.redact(paths)[0].decode("utf-8")


class Forms(unittest.TestCase):
    def test_paths_keep_the_file_name_only(self):
        for text, wanted in PATHS.items():
            with self.subTest(text):
                self.assertEqual(cleaned(text), wanted)
                self.assertEqual(cleaned("at " + text + "\nnext"), "at " + wanted + "\nnext")

    def test_secrets_go_and_leave_no_signature(self):
        for text in SECRETS:
            with self.subTest(text):
                out = cleaned("before\n" + text + "\nafter it")
                self.assertNotIn("hunter", out)
                self.assertNotIn("two", out)
                self.assertTrue(out.startswith("before\n") and out.endswith("\nafter it"), out)
                self.assertFalse(any(p.search(out.encode()) for p in sb.SENSITIVE), out)
                self.assertEqual(cleaned(out), out)

    def test_innocent_text_stays(self):
        for text in INNOCENT:
            with self.subTest(text):
                self.assertEqual(cleaned(text), text)

    def test_a_long_line_is_quick(self):
        started = time.monotonic()
        for unit in ("token", "a", "\\", "/a", "password-", "://a", "-"):
            cleaned(unit * 40000)
        self.assertLess(time.monotonic() - started, 20)

    def test_the_whole_bundle(self):
        work = Path(tempfile.mkdtemp())
        (work / "diag").mkdir()
        text = "\n".join((*PATHS, *SECRETS))
        (work / "diag" / "fault.log").write_text(text, encoding="utf-8")
        inputs, _info = sb.stage_local_inputs(work / "diag", text, text, work / "stage", ids={"secret": "hunter"})
        sb.assemble(work / "stage", work / "b.zip", inputs, candidate_id="local", support_case_id="local")
        self.assertEqual(sb.verify(work / "b.zip"), ())
        with zipfile.ZipFile(work / "b.zip") as archive:
            for name in ("fault.log", "report-view.txt", "system.txt"):
                body = archive.read(name).decode("utf-8")
                for word in ("hunter", "filesrv01", "AcmeAero", "bobby"):
                    self.assertNotIn(word, body, name)
                self.assertIn("spar.step", body)


if __name__ == "__main__":
    unittest.main()
