import copy
import os
import unittest
from unittest.mock import patch
from taller2.saga import inventario as modulo

URLS = ['http://nodo1:5000', 'http://nodo2:5000', 'http://nodo3:5000']


def flota(lider=3, epoca=27):
    return {u: {'nodo': n, 'lider': lider, 'epoca': epoca,
                'rol': 'líder' if n == lider else 'seguidor'}
            for n, u in enumerate(URLS, 1)}


class DescubrimientoTests(unittest.TestCase):
    def setUp(self):
        self.estados = flota()
        self.peticiones = []
        self.caidos = set()
        self.enlaces_caidos = set()
        self.env = patch.dict(os.environ, {'SAGA_NODOS_URLS': ','.join(URLS)})
        self.env.start()
        self.mock = patch.object(modulo, 'consultar_api', side_effect=self.api)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.addCleanup(self.env.stop)

    def api(self, url, ruta, token, datos=None):
        self.peticiones.append((url, ruta, datos))
        if url in self.caidos:
            raise OSError('inaccesible')
        estado = self.estados[url]
        if ruta == '/estado':
            return copy.deepcopy(estado)
        if ruta == '/asignar':
            return {'accepted': True, 'operation': {'id': datos['request_id']}}
        maestro = estado['nodo'] == estado['lider']
        return {'source': 'local_redis', 'backend': {
            'role': 'master' if maestro else 'slave',
            'master_replid': 'stream-' + str(estado['lider']),
            'master_link_status': 'down' if url in self.enlaces_caidos else 'up'},
            'inventory': {'node2': {'winner_operation': 'id-prueba'}}}

    def test_lider3_y_replica_distinta(self):
        self.assertEqual(modulo.descubrir_inventario('token'), (URLS[2], URLS[0]))

    def test_no_elige_el_id_mayor_si_hay_otra_epoca(self):
        self.estados = flota(lider=1, epoca=29)
        self.assertEqual(modulo.descubrir_inventario('token'), (URLS[0], URLS[1]))

    def test_descarta_lider_obsoleto_de_epoca_anterior(self):
        self.estados[URLS[1]] = flota(lider=2, epoca=26)[URLS[1]]
        self.assertEqual(modulo.descubrir_inventario('token'), (URLS[2], URLS[0]))

    def test_ambiguedad_no_produce_escritura(self):
        self.estados[URLS[1]]['lider'] = 2
        with self.assertRaises(RuntimeError):
            modulo.replicar_cpu('id-prueba', lider_url=URLS[1], replica_url=URLS[2],
                                token='token', recurso='node2', cantidad=1)
        self.assertFalse(any(r == '/asignar' for _, r, _ in self.peticiones))

    def test_no_retrocede_a_lider_obsoleto_si_el_actual_cayo(self):
        self.caidos.add(URLS[2])
        self.estados[URLS[1]] = flota(lider=2, epoca=26)[URLS[1]]
        with self.assertRaises(RuntimeError):
            modulo.descubrir_inventario('token')

    def test_tolera_un_seguidor_caido(self):
        self.caidos.add(URLS[0])
        self.assertEqual(modulo.descubrir_inventario('token'), (URLS[2], URLS[1]))

    def test_rechaza_identidad_duplicada(self):
        self.estados[URLS[2]] = copy.deepcopy(self.estados[URLS[0]])
        with self.assertRaises(RuntimeError):
            modulo.descubrir_inventario('token')

    def test_no_elige_replica_desconectada(self):
        self.enlaces_caidos.add(URLS[0])
        self.assertEqual(modulo.descubrir_inventario('token'), (URLS[2], URLS[1]))

    def test_no_confirma_sin_replicas(self):
        self.enlaces_caidos.update(URLS[:2])
        with self.assertRaises(RuntimeError):
            modulo.descubrir_inventario('token')

    def test_no_selecciona_una_replica_que_sigue_otro_stream(self):
        original = self.api
        def otro_stream(url, ruta, token, datos=None):
            resultado = original(url, ruta, token, datos)
            if url == URLS[0] and ruta == '/inventario':
                resultado['backend']['master_replid'] = 'stream-anterior'
            return resultado
        self.mock.stop()
        with patch.object(modulo, 'consultar_api', side_effect=otro_stream):
            self.assertEqual(modulo.descubrir_inventario('token'), (URLS[2], URLS[1]))

    def test_post_va_al_lider_descubierto_con_el_uuid_original(self):
        modulo.replicar_cpu('id-prueba', lider_url=URLS[1], replica_url=URLS[2],
                            token='token', recurso='node2', cantidad=1)
        escrituras = [(u, d) for u, r, d in self.peticiones if r == '/asignar']
        self.assertEqual(escrituras, [(URLS[2], {
            'request_id': 'id-prueba', 'request': {'resource': 'node2', 'amounts': {
                'cpu': 1, 'memory_mb': 0, 'bandwidth_mbps': 0}}})])


if __name__ == '__main__':
    unittest.main(verbosity=2)
