import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone


def generar_id_sesion():
  return str(uuid.uuid4())


class Libro(models.Model):
  titulo = models.CharField(max_length=200)
  autor = models.CharField(max_length=100)
  descripcion = models.TextField(blank=True)
  disponible = models.BooleanField(default=True)

  def __str__(self):
    return self.titulo


class SesionUsuario(models.Model):
  usuario = models.ForeignKey(
      settings.AUTH_USER_MODEL,
      on_delete=models.CASCADE,
      related_name="sesiones_jwt",
  )
  token_id = models.CharField(
      max_length=64, default=generar_id_sesion, unique=True, editable=False
  )
  jti_refresh = models.CharField(max_length=255, blank=True, null=True)
  user_agent = models.CharField(max_length=255, blank=True)
  ip_address = models.GenericIPAddressField(blank=True, null=True)
  activa = models.BooleanField(default=True)
  creada_en = models.DateTimeField(auto_now_add=True)
  expira_en = models.DateTimeField()
  revocada_en = models.DateTimeField(blank=True, null=True)

  class Meta:
    ordering = ["-creada_en"]

  def esta_vigente(self):
    return self.activa and timezone.now() < self.expira_en

  def revocar(self):
    self.activa = False
    self.revocada_en = timezone.now()
    self.save(update_fields=["activa", "revocada_en"])

  def __str__(self):
    estado = "Activa" if self.esta_vigente() else "Inactiva/Revocada"
    return f"{self.usuario.username} - {self.token_id} ({estado})"