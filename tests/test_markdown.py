"""Formatação segura sem executar HTML, comandos ou conteúdo dos modelos."""

import unittest
from instances.markdown import blocks, inline


class MarkdownTest(unittest.TestCase):
    def test_blocos_de_titulo_lista_citacao_e_codigo(self):
        result = blocks('# Título\n\n- Um\n- Dois\n\n> Citação\n\n```python\nprint(1)\n```')
        self.assertEqual([kind for kind, _, _ in result], ['heading', 'text', 'quote', 'code'])
        self.assertEqual(result[-1], ('code', 'print(1)', 'python'))
        self.assertEqual(result[1][1], '• Um\n• Dois')

    def test_inline_escapa_html_e_preserva_links_http(self):
        result = inline('<script>x</script> **forte** *ênfase* `x < y` [site](https://example.com?a=1&b=2)')
        self.assertNotIn('<script>', result)
        self.assertIn('&lt;script&gt;', result)
        self.assertIn('<b>forte</b>', result)
        self.assertIn('<i>ênfase</i>', result)
        self.assertIn('<tt>x &lt; y</tt>', result)
        self.assertIn('href="https://example.com?a=1&amp;b=2"', result)

    def test_links_de_arquivo_javascript_e_urls_invalidas_nao_sao_ativados(self):
        for text in ('[x](file:///tmp/x)', '[x](javascript:alert(1))', '[x](http://[invalid)',
                     '[x](https://user:pass@example.com)'):
            with self.subTest(text=text):
                self.assertNotIn('<a ', inline(text))

    def test_fence_incompleta_e_resposta_extensa(self):
        self.assertEqual(blocks('```sh\necho 1')[-1], ('code', 'echo 1', 'sh'))
        text = '\n\n'.join('# Título ' + str(i) for i in range(1000))
        parsed = blocks(text)
        self.assertLessEqual(len(parsed), 302)
        self.assertIn('999', parsed[-1][1])
