import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from uuid import uuid4

try:
    from taller2.productor import broker_metricas as modulo
except ModuleNotFoundError:
    import broker_metricas as modulo


class ErrorBroker(Exception):
    pass


PIKA = SimpleNamespace(BasicProperties=lambda **campos: SimpleNamespace(**campos),
                       exceptions=SimpleNamespace(AMQPError=ErrorBroker))


class Pruebas(unittest.TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.gettempdir()) / ("pf_publicador_test_" + uuid4().hex)
        self.carpeta.mkdir()
        self.ruta = self.carpeta / "metricas.sqlite3"
        self.addCleanup(self.limpiar)
        self.cola = modulo.ColaMetricas(self.ruta, "nodo5")
        self.metricas = {"cpu": 25.5, "memoria": 40.1, "origen": "/host/proc"}

    def limpiar(self):
        for ruta in self.carpeta.iterdir():
            if ruta.parent.resolve() != self.carpeta.resolve() or not ruta.is_file():
                raise RuntimeError("Ruta de limpieza inesperada")
            ruta.unlink()
        self.carpeta.rmdir()

    def test_cache_y_reloj_sobreviven_a_reabrir_la_base(self):
        primero = self.cola.encolar(self.metricas, 100)
        nueva = modulo.ColaMetricas(self.ruta, "nodo5")
        self.assertEqual(nueva.pendiente()[0], primero["message_id"])
        segundo = nueva.encolar(self.metricas, 101)
        self.assertEqual(segundo["lamport_time"], primero["lamport_time"] + 1)

    def test_no_permite_usar_volumen_de_otro_agente(self):
        with self.assertRaises(ValueError):
            modulo.ColaMetricas(self.ruta, "nodo1")

    def test_fallo_de_publicacion_conserva_mismo_uuid_y_cuerpo(self):
        self.cola.encolar(self.metricas, 100)
        antes = self.cola.pendiente()
        def fallar(**_):
            raise ErrorBroker()
        with self.assertRaises(ErrorBroker):
            modulo.publicar_uno(SimpleNamespace(basic_publish=fallar), self.cola, PIKA)
        self.assertEqual(self.cola.pendiente(), antes)

    def test_nack_conserva_mensaje_pendiente(self):
        e = self.cola.encolar(self.metricas, 100)
        with self.assertRaises(ErrorBroker):
            modulo.publicar_uno(SimpleNamespace(basic_publish=lambda **_: False), self.cola, PIKA)
        self.assertEqual(self.cola.pendiente()[0], e["message_id"])

    def test_solo_marca_enviada_despues_de_confirmar_y_usa_mensaje_persistente(self):
        e = self.cola.encolar(self.metricas, 100)
        def publicar(**argumentos):
            self.assertIsNotNone(self.cola.pendiente())
            self.assertEqual(argumentos["routing_key"], "metrics")
            self.assertTrue(argumentos["mandatory"])
            self.assertEqual(argumentos["properties"].delivery_mode, 2)
            self.assertEqual(argumentos["properties"].message_id, e["message_id"])
            self.assertEqual(json.loads(argumentos["body"]), e)
        publicado = modulo.publicar_uno(SimpleNamespace(basic_publish=publicar), self.cola, PIKA)
        self.assertEqual(publicado, e)
        self.assertIsNone(self.cola.pendiente())

    def test_vacia_no_publica(self):
        self.assertIsNone(modulo.publicar_uno(SimpleNamespace(), self.cola, PIKA))

    def test_pendientes_salen_en_orden_del_reloj(self):
        e1 = self.cola.encolar(self.metricas, 100)
        e2 = self.cola.encolar(self.metricas, 101)
        self.assertEqual(self.cola.pendiente()[0], e1["message_id"])
        self.cola.confirmar(e1["message_id"])
        self.assertEqual(self.cola.pendiente()[0], e2["message_id"])

    def test_metrica_invalida_no_avanza_reloj(self):
        with self.assertRaises(ValueError):
            self.cola.encolar(dict(self.metricas, cpu=float("nan")), 100)
        with self.assertRaises(ValueError):
            self.cola.encolar(dict(self.metricas, memoria=101), 100)
        self.assertEqual(self.cola.encolar(self.metricas, 101)["lamport_time"], 1)


if __name__ == "__main__":
    unittest.main()
