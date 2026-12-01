from functools import wraps
from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse


def login_requerido_libreria(view_func):
  """Decorador personalizado con functools.wraps para proteger vistas HTML de la librería."""

  @wraps(view_func)
  def _wrapped_view(request, *args, **kwargs):
    # Verifica sesión activa de Django
    if request.user.is_authenticated:
      return view_func(request, *args, **kwargs)

    # Verifica si viene un token Bearer en los headers (útil para pruebas con clientes API)
    auth_header = request.META.get("HTTP_AUTHORIZATION", "")
    if auth_header.startswith("Bearer ") and len(auth_header.split(" ")) == 2:
      return view_func(request, *args, **kwargs)

    messages.warning(
        request, "Debes iniciar sesión para acceder a esta sección."
    )
    login_url = reverse("login")  # Ajusta el nombre si tu ruta de login se llama distinto
    return redirect(f"{login_url}?next={request.path}")

  return _wrapped_view