"""Extração, seleção de trechos e limites do RAG local."""

from collections import Counter
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from instances.rag import (Documento, Trecho, carregar_documento, contexto_rag,
                           recuperar, tokens)


class RagTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def document(self, name, text):
        path = self.folder / name
        path.write_text(text, encoding='utf-8')
        return carregar_documento(str(path))

    def test_recupera_texto_por_termos_com_acentos_e_identifica_fonte(self):
        docs = [self.document('guia.md', '# Instalação\nInstale o pacote com dnf.'),
                self.document('horta.txt', 'Regue as plantas pela manhã.')]
        result = recuperar(docs, 'Como realizar a instalacao?')
        self.assertEqual(len(result), 1)
        self.assertIn('guia.md', result[0].fonte)
        context, sources = contexto_rag(docs, 'instalação')
        self.assertIn('Instale o pacote', context)
        self.assertIn('[1] guia.md', sources)
        self.assertNotIn('horta.txt', sources)

    def test_pergunta_sem_correspondencia_nao_recebe_trechos_arbitrarios(self):
        doc = self.document('horta.txt', 'Regue as plantas pela manhã.')
        self.assertEqual(recuperar([doc], 'Preço do computador'), [])
        context, sources = contexto_rag([doc], 'Preço do computador')
        self.assertTrue(context.endswith('[]'))
        self.assertIn('nenhum trecho relevante', sources)
        self.assertIn('Há documentos anexados', context)

    def test_explique_o_texto_envia_documento_sem_exigir_palavras_chave(self):
        doc = self.document('estudo.txt', 'As abelhas transportam pólen entre flores.')
        for pergunta in ('explique o texto', 'resuma esse documento',
                         'Faça um resumo desse documento',
                         'me ajude a entender este texto', 'analise o PDF',
                         'Sobre o que é esse texto?'):
            with self.subTest(pergunta=pergunta):
                context, sources = contexto_rag([doc], pergunta)
                self.assertIn('As abelhas transportam pólen', context)
                self.assertIn('estudo.txt', sources)
                self.assertNotIn('nenhum trecho relevante', sources)
                self.assertNotIn('seleção parcial', sources)

    def test_pedido_especifico_nao_vira_visao_geral_por_conter_explique(self):
        doc = self.document('horta.txt', 'Regue as plantas pela manhã.')
        self.assertEqual(recuperar([doc], 'Explique o preço do computador'), [])

    def test_visao_geral_longa_inclui_inicio_fim_e_avisa_selecao_parcial(self):
        doc = self.document('longo.txt', 'INTRODUCAO ' + 'conteudo do estudo ' * 900
                            + ' CONCLUSAO')
        trechos = recuperar([doc], 'explique o texto')
        self.assertLessEqual(sum(len(t.texto) for t in trechos), 8000)
        self.assertIn('INTRODUCAO', trechos[0].texto)
        self.assertIn('CONCLUSAO', trechos[-1].texto)
        context, sources = contexto_rag([doc], 'explique o texto')
        self.assertIn('seleção parcial', sources)
        self.assertIn('não afirme ter analisado', context)

    def test_visao_geral_distribui_contexto_entre_os_documentos(self):
        docs = [self.document(f'estudo-{i}.txt', f'Tema {i}. ' * 1000)
                for i in range(20)]
        trechos = recuperar(docs, 'resuma os documentos')
        self.assertEqual(len({t.fonte.split(' — ')[0] for t in trechos}), 20)
        self.assertLessEqual(sum(len(t.texto) for t in trechos), 8000)

    def test_limite_de_quatro_trechos_e_divisao_de_documentos_longos(self):
        doc = self.document('grande.txt', 'instalação de pacotes no sistema. ' * 200)
        self.assertGreater(len(doc.trechos), 4)
        self.assertTrue(all(len(t.texto) <= 1000 for t in doc.trechos))
        self.assertEqual(len(recuperar([doc], 'instalação')), 4)

    def test_rejeita_formato_vazio_codificacao_e_tamanho(self):
        for name, content in [('vazio.txt', b''), ('texto.txt', b'\xff'),
                              ('arquivo.exe', b'conteudo')]:
            path = self.folder / name
            path.write_bytes(content)
            with self.assertRaises(ValueError):
                carregar_documento(str(path))
        with patch('instances.rag.MAX_BYTES', 1):
            with self.assertRaisesRegex(ValueError, '10 MB'):
                self.document('grande.md', 'arquivo muito grande')

    def test_pdf_sem_extrator_informa_dependencia(self):
        path = self.folder / 'arquivo.pdf'
        path.write_bytes(b'%PDF')
        with patch('instances.rag.subprocess.run', side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError, 'poppler-utils'):
                carregar_documento(str(path))

    @unittest.skipUnless(shutil.which('pdftotext'), 'Poppler indisponível')
    def test_pdf_real_preserva_numero_da_pagina(self):
        # PDF mínimo, com duas páginas de texto, sem dependência de geradores.
        objects = [
            b'<< /Type /Catalog /Pages 2 0 R >>',
            b'<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >>',
            b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        ]
        for text in ('Plantas precisam de agua.', 'O prazo de entrega e 15 dias.'):
            stream = f'BT /F1 12 Tf 20 250 Td ({text}) Tj ET'.encode()
            objects.append(f'<< /Length {len(stream)} >>\nstream\n'.encode()
                           + stream + b'\nendstream')
        pdf = b'%PDF-1.4\n'
        offsets = [0]
        for index, obj in enumerate(objects, 1):
            offsets.append(len(pdf))
            pdf += f'{index} 0 obj\n'.encode() + obj + b'\nendobj\n'
        xref = len(pdf)
        pdf += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
        pdf += b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets[1:])
        pdf += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF'.encode()
        path = self.folder / 'prazos.pdf'
        path.write_bytes(pdf)
        doc = carregar_documento(str(path))
        result = recuperar([doc], 'Qual o prazo de entrega?')
        self.assertEqual(len(result), 1)
        self.assertIn('página 2', result[0].fonte)
        self.assertIn('15 dias', result[0].texto)


def documento_falso(nome='guia.txt', texto='O prazo de entrega é de 15 dias.'):
    return Documento('/tmp/' + nome, nome,
                     (Trecho(nome + ' — trecho 1', texto, Counter(tokens(texto))),), len(texto))
