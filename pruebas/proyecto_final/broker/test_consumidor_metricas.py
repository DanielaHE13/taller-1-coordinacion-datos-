import contextlib
import io
import json
import sqlite3
import unittest
from uuid import uuid4

try:
    from taller2.coordinador import consumir_metricas as modulo
except ModuleNotFoundError:
    import consumir_metricas as modulo


def evento(nodo="nodo5", reloj=1, cpu=25):
    return {"message_id": str(uuid4()), "node_id": nodo, "lamport_time": reloj,
            "data": {"timestamp": 1796140000, "cpu_usage": cpu, "memory_usage": 40}}


class Canal:
    def __init__(self, db):
        self.db = db
        self.acks = []

    def basic_ack(self, delivery_tag):
        if self.db.in_transaction:
            raise AssertionError("ACK antes del commit")
        if not self.db.execute("SELECT COUNT(*) FROM eventos_procesados").fetchone()[0]:
            raise AssertionError("ACK sin persistencia")
        self.acks.append(delivery_tag)


class Pruebas(unittest.TestCase):
    def setUp(self):
        self.db = modulo.abrir_base(":memory:")
        self.addCleanup(self.db.close)
        self.canal = Canal(self.db)

    def procesar(self, lote):
        with contextlib.redirect_stdout(io.StringIO()):
            return list(modulo.procesar_lote(self.db, self.canal, lote))

    def test_orden_por_lamport_y_nodo_con_ack_despues_de_commit(self):
        self.procesar([(1, evento("nodo5", 3)), (2, evento("nodo5", 1)), (3, evento("nodo2", 1))])
        self.assertEqual(self.canal.acks, [3, 2, 1])

    def test_duplicado_no_se_procesa_dos_veces(self):
        e = evento()
        self.procesar([(1, e), (2, e)])
        self.assertEqual(self.canal.acks, [1, 2])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM eventos_procesados").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT valor FROM reloj").fetchone()[0], 2)

    def test_uuid_reutilizado_con_otro_contenido_se_aisla(self):
        e = evento()
        self.procesar([(1, e)])
        otro = dict(e, data=dict(e["data"], cpu_usage=99))
        aislados = self.procesar([(2, otro)])
        self.assertEqual(self.canal.acks, [1])
        self.assertEqual(len(aislados), 1)
        self.assertEqual(self.db.execute("SELECT cpu FROM metricas_actuales").fetchone()[0], 25)

    def test_evento_tardio_no_reemplaza_metrica_mas_nueva(self):
        self.procesar([(1, evento(reloj=3, cpu=70))])
        self.procesar([(2, evento(reloj=2, cpu=10))])
        self.assertEqual(self.db.execute("SELECT lamport, cpu FROM metricas_actuales").fetchone(), (3, 70))
        self.assertEqual(len(self.canal.acks), 2)

    def test_fallo_al_guardar_no_envia_ack(self):
        self.db.execute("DROP TABLE eventos_procesados")
        self.db.commit()
        with self.assertRaises(sqlite3.OperationalError):
            self.procesar([(1, evento())])
        self.assertEqual(self.canal.acks, [])

    def test_rechaza_contrato_invalido_y_valores_no_finitos(self):
        for cambio in ({"data": {}}, {"lamport_time": True},
                       {"data": {"cpu_usage": float("nan"), "memory_usage": 5, "timestamp": 1}},
                       {"extra": float("inf")}):
            e = dict(evento(), **cambio)
            with self.subTest(cambio=cambio), self.assertRaises(modulo.EventoInvalido):
                modulo.validar(json.dumps(e).encode(), e["message_id"])

    def test_rechaza_id_distinto_en_amqp(self):
        e = evento()
        with self.assertRaises(modulo.EventoInvalido):
            modulo.validar(json.dumps(e).encode(), str(uuid4()))

    def test_acepta_evento_valido(self):
        e = evento()
        self.assertEqual(modulo.validar(json.dumps(e).encode(), e["message_id"]), e)


if __name__ == "__main__":
    unittest.main()
