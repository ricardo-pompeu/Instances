"""Modelo determinístico para testar o fluxo sem rede ou downloads."""


class FakeEmbeddings:
    def __init__(self):
        self.calls = []

    def preparar(self, preferido, progresso, cancelar):
        return preferido or 'fake-embedding'

    def embed(self, modelo, textos, consulta=False):
        self.calls.append((modelo, list(textos), consulta))
        return [[1.0, 0.0, 0.0] if any(word in t.lower() for word in
                 ('prazo', 'entrega', 'dias', 'quinze', 'teletrabalho', 'casa'))
                else [0.0, 1.0, 0.0] for t in textos]
