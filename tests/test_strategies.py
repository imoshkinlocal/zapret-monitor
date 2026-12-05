"""Strategy parsing for the old winws flags and the winws2 lua options."""

import tempfile
import unittest
from pathlib import Path

from core import strategies


class StrategyFactsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_lua_desync_is_parsed(self):
        path = self.write(
            "general (ALT2).bat",
            "start winws2.exe --wf-tcp-out=443 ^\n"
            "--lua-desync=fake:blob=fake_default_tls:"
            "tls_mod=rnd,dupsid,sni=www.google.com:"
            "tcp_seq=2:tcp_ts_up:ip_id=zero:repeats=6 ^\n"
            "--lua-desync=multisplit:pos=1,sld+1,midsld+1:"
            "seqovl=620:seqovl_pattern=tls_google2 ^\n"
            "--lua-desync=udplen:increment=32:min=1200:max=1300\n",
        )
        facts = strategies.strategy_facts(path)
        self.assertEqual(facts.techniques, ["fake", "multisplit", "udplen"])
        self.assertEqual(facts.technique_labels[0], "фейковый пакет")
        self.assertIn("растяжение UDP", facts.technique_labels)
        self.assertEqual(
            facts.fooling_labels, ["сдвиг seq", "TCP timestamp", "нулевой IP ID"]
        )
        self.assertEqual(facts.split_pos, ["1", "midsld+1", "sld+1"])
        self.assertEqual(facts.seqovl, ["620"])
        self.assertEqual(facts.repeats, 6)
        self.assertTrue(facts.fake_sni)
        self.assertIn("SNI в фейковом TLS ClientHello", facts.substitutes)

    def test_fakedsplit_and_hostfakesplit_are_parsed(self):
        path = self.write(
            "general (FAKE TLS AUTO ALT).bat",
            "--lua-desync=fakedsplit:pos=1,sld+2,midsld-1:nofake4:"
            "tcp_seq=2:tcp_ack=-66000:tcp_ts_up:repeats=8\n"
            "--lua-desync=hostfakesplit:host=ozon.ru:tcp_ts=-600000:"
            "tcp_md5:repeats=4\n",
        )
        facts = strategies.strategy_facts(path)
        self.assertEqual(facts.techniques, ["fakedsplit", "hostfakesplit"])
        self.assertIn("фейковое дробление", facts.technique_labels)
        self.assertIn("подмена SNI", facts.technique_labels)
        self.assertEqual(
            facts.fooling_labels,
            ["сдвиг seq", "сдвиг ACK", "TCP timestamp", "MD5 signature"],
        )
        self.assertEqual(facts.split_pos, ["1", "midsld-1", "sld+2"])
        self.assertEqual(facts.repeats, 8)

    def test_old_dpi_desync_still_parsed(self):
        path = self.write(
            "general (ALT1).bat",
            "rem --dpi-desync=fake,multisplit --dpi-desync-split-pos=1 "
            "--dpi-desync-fooling=md5sig --dpi-desync-repeats=4\n",
        )
        facts = strategies.strategy_facts(path)
        self.assertEqual(facts.techniques, ["fake", "multisplit"])
        self.assertEqual(facts.fooling_labels, ["MD5 signature"])
        self.assertEqual(facts.split_pos, ["1"])
        self.assertEqual(facts.repeats, 4)

    def test_describe_strategy_names_techniques_and_masking(self):
        path = self.write(
            "general.bat",
            "--lua-desync=fake:blob=tls_google:tcp_ts=-600000:repeats=6\n",
        )
        text = strategies.describe_strategy(path)
        self.assertIn("Техника: фейковый пакет", text)
        self.assertIn("маскировка: TCP timestamp", text)
        self.assertIn("до 6 повторов", text)


if __name__ == "__main__":
    unittest.main()
