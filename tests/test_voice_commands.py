import unittest

from voicetyper.voice_commands import apply_voice_commands


class VoiceCommandsTests(unittest.TestCase):
    def test_disabled_returns_text_unchanged(self):
        res = apply_voice_commands("Cześć usuń ostatnie słowo", enabled=False)
        self.assertEqual(res.text, "Cześć usuń ostatnie słowo")
        self.assertEqual(res.delete_words, 0)
        self.assertFalse(res.delete_sentence)
        self.assertFalse(res.press_enter)

    def test_inline_delete_last_word_polish_and_english(self):
        res_pl = apply_voice_commands("Spotkamy się jutro usuń ostatnie słowo pojutrze.")
        self.assertEqual(res_pl.text, "Spotkamy się pojutrze.")
        self.assertEqual(res_pl.delete_words, 0)

        res_en = apply_voice_commands("Let us meet tomorrow delete last word Friday")
        self.assertEqual(res_en.text, "Let us meet Friday")
        self.assertEqual(res_en.delete_words, 0)

    def test_standalone_delete_word_requests_external_delete(self):
        res = apply_voice_commands("Usuń ostatnie słowo.")
        self.assertEqual(res.text, "")
        self.assertEqual(res.delete_words, 1)

        res2 = apply_voice_commands("cofnij ostatnie słowo, cofnij ostatnie słowo")
        self.assertEqual(res2.text, "")
        self.assertEqual(res2.delete_words, 2)

    def test_delete_last_sentence_inline_and_standalone(self):
        inline = apply_voice_commands("Pierwsze zdanie. Drugie błędne zdanie. Usuń ostatnie zdanie")
        self.assertEqual(inline.text, "Pierwsze zdanie.")
        self.assertFalse(inline.delete_sentence)

        wipe_current = apply_voice_commands("Błędne zdanie skasuj ostatnie zdanie")
        self.assertEqual(wipe_current.text, "")
        self.assertFalse(wipe_current.delete_sentence)

        standalone = apply_voice_commands("Delete last sentence.")
        self.assertEqual(standalone.text, "")
        self.assertTrue(standalone.delete_sentence)

    def test_new_paragraph_and_new_line(self):
        res = apply_voice_commands("Cześć nowy akapit Jak leci nowa linia Pozdrawiam")
        self.assertEqual(res.text, "Cześć\n\nJak leci\nPozdrawiam")

        pure_para = apply_voice_commands("Nowy akapit.")
        self.assertEqual(pure_para.text, "\n\n")

    def test_send_command_requires_opt_in(self):
        off = apply_voice_commands("Spotkamy się o piątej wyślij", allow_send=False)
        self.assertEqual(off.text, "Spotkamy się o piątej wyślij")
        self.assertFalse(off.press_enter)

        on = apply_voice_commands("Spotkamy się o piątej wyślij wiadomość.", allow_send=True)
        self.assertEqual(on.text, "Spotkamy się o piątej")
        self.assertTrue(on.press_enter)

        on_en = apply_voice_commands("Sounds good send message!", allow_send=True)
        self.assertEqual(on_en.text, "Sounds good")
        self.assertTrue(on_en.press_enter)


if __name__ == "__main__":
    unittest.main()
