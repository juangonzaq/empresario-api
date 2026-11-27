"""El motivo de la conexión SUNAT nunca sale con el error crudo del navegador."""

from django.test import SimpleTestCase

from accounts.models import Organization, SunatCredential
from accounts.serializers import SunatCredentialSerializer


class LastErrorLimpioTests(SimpleTestCase):
    def _leer(self, texto):
        cred = SunatCredential(sol_username="U", last_error=texto)
        cred.organization = Organization(ruc="20604442533")
        return SunatCredentialSerializer(cred).data["last_error"]

    def test_un_error_viejo_de_playwright_sale_limpio(self):
        texto = self._leer(
            "Browser automation failed: Page.evaluate: ReferenceError: ejecuta is not "
            "defined at eval (eval at evaluate (:311:30), <anonymous>:1:11)"
        )
        self.assertNotIn("ReferenceError", texto)
        self.assertNotIn("ejecuta", texto)
        self.assertNotIn("Browser", texto)
        self.assertIn("vuelve a intentarlo", texto)

    def test_un_mensaje_de_sunat_pasa_intacto(self):
        self.assertEqual(self._leer("SUNAT no aceptó el usuario o la clave SOL."),
                         "SUNAT no aceptó el usuario o la clave SOL.")
