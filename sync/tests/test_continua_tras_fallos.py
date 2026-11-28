"""Un paso que falla no corta a los demás, y todo queda listado.

Caso real (6-nov): el menú de SOL no cargó en Comprobantes a las 04:00; el
trabajo lo tomó como clave rechazada y omitió Recibos, SUNAFIL y el Buzón,
que hacen su propio login y habrían entrado. Después la credencial quedó
«rechazada» y el reparto diario se la saltó tres semanas sin dejar ni un
registro en el historial.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from accounts.models import SunatCredential, SunatConnectionStatus
from core.testing import TenantAPITestCase
from remype.models import RemypeCheck
from sync.models import JobKind, JobStatus, StepStatus, SyncJob
from sync.services import (
    CLAVE_RECHAZADA, PAUSA_POR_RECHAZOS, _execute,
)
from sync.sources import LoginFailed, SOURCES_BY_KEY, SourceFailed, _remype


def _ok(_c, _k):
    return {"ok": 1}


def _cae(_c, _k):
    raise SourceFailed("el portal no respondió")


def _rechaza(_c, _k):
    raise LoginFailed("SUNAT no aceptó la clave")


class ContinuaTrasFallosTests(TenantAPITestCase):
    PASOS = ["cpe", "rhe", "suppliers", "mailbox", "analytics"]

    def setUp(self):
        self.credencial = SunatCredential(
            organization=self.organization, sol_username="CONSULTA1",
            status=SunatConnectionStatus.CONNECTED,
        )
        self.credencial.set_password("clave-sol")
        self.credencial.save()

    def _correr(self, **runs):
        fuentes = {
            k: replace(SOURCES_BY_KEY[k], run=runs.get(k, _ok)) for k in self.PASOS
        }
        job = SyncJob.objects.create(
            organization=self.organization, kind=JobKind.DAILY,
            steps=[{"key": k, "label": k, "status": "pendiente", "detail": ""}
                   for k in self.PASOS],
        )
        with patch("sync.services.SOURCES_BY_KEY", fuentes), \
             patch("billing.services.has_paid_plan", return_value=True):
            _execute(job)
        job.refresh_from_db()
        return job, {s["key"]: s for s in job.steps}

    def test_un_portal_caido_no_corta_a_los_demas(self):
        job, pasos = self._correr(cpe=_cae)

        self.assertEqual(pasos["cpe"]["status"], StepStatus.FAILED)
        for k in ("rhe", "suppliers", "mailbox", "analytics"):
            self.assertEqual(pasos[k]["status"], StepStatus.DONE, k)
        self.assertEqual(job.status, JobStatus.PARTIAL)

    def test_un_rechazo_suelto_no_omite_el_buzon(self):
        """Lo que pasó el 6-nov: un solo portal «rechaza» y el resto entra."""
        job, pasos = self._correr(cpe=_rechaza)

        self.assertEqual(pasos["cpe"]["status"], StepStatus.FAILED)
        self.assertEqual(pasos["rhe"]["status"], StepStatus.DONE)
        self.assertEqual(pasos["mailbox"]["status"], StepStatus.DONE)
        # Y como otro portal sí entró, la clave vuelve a darse por buena.
        self.credencial.refresh_from_db()
        self.assertEqual(self.credencial.status, SunatConnectionStatus.CONNECTED)

    def test_dos_rechazos_pausan_los_pasos_sol_que_faltan(self):
        job, pasos = self._correr(cpe=_rechaza, rhe=_rechaza)

        self.assertEqual(pasos["mailbox"]["status"], StepStatus.SKIPPED)
        self.assertEqual(pasos["mailbox"]["detail"], PAUSA_POR_RECHAZOS)
        # Lo que no usa la clave SOL sigue corriendo.
        self.assertEqual(pasos["suppliers"]["status"], StepStatus.DONE)
        self.assertEqual(pasos["analytics"]["status"], StepStatus.DONE)

    def test_con_la_clave_rechazada_no_se_toca_sol_pero_el_dia_queda(self):
        self.credencial.status = SunatConnectionStatus.INVALID
        self.credencial.save()
        llamado = []

        def no_deberia(_c, _k):
            llamado.append(True)
            return {}

        job, pasos = self._correr(cpe=no_deberia, rhe=no_deberia, mailbox=no_deberia)

        self.assertEqual(llamado, [])
        for k in ("cpe", "rhe", "mailbox"):
            self.assertEqual(pasos[k]["status"], StepStatus.SKIPPED, k)
            self.assertEqual(pasos[k]["detail"], CLAVE_RECHAZADA)
        self.assertEqual(pasos["suppliers"]["status"], StepStatus.DONE)
        self.assertIsNotNone(job.finished_at)


class RemypeUnaVezAlMesTests(TestCase):
    RUC = "20604442533"

    def _creds(self):
        from types import SimpleNamespace
        return SimpleNamespace(ruc=self.RUC, username="U", password="P")

    def _intento(self, fecha, ok):
        RemypeCheck.objects.create(
            ruc=self.RUC, checked_on=fecha, succeeded=ok, is_registered=ok,
            changed=False, message="" if ok else "timeout", payload={},
        )

    def test_la_manual_no_repite_si_ya_se_intento_este_mes(self):
        self._intento(timezone.localdate(), ok=False)
        with patch("remype.services.RemypeSynchronizer") as sync:
            resultado = _remype(self._creds(), "manual")
        sync.return_value.run.assert_not_called()
        self.assertIn("una vez al mes", resultado["al día"])

    def test_la_manual_consulta_si_este_mes_no_hubo_intento(self):
        self._intento(timezone.localdate().replace(day=1) - timezone.timedelta(days=1), ok=True)
        with patch("remype.services.RemypeSynchronizer") as sync:
            sync.return_value.run.return_value = type("R", (), {"failed": 0, "checked": 1})()
            _remype(self._creds(), "manual")
        sync.return_value.run.assert_called_once()

    def test_el_boton_de_su_seccion_siempre_consulta(self):
        self._intento(timezone.localdate(), ok=True)
        with patch("remype.services.RemypeSynchronizer") as sync:
            sync.return_value.run.return_value = type("R", (), {"failed": 0, "checked": 1})()
            _remype(self._creds(), "nuevos")
        sync.return_value.run.assert_called_once()
