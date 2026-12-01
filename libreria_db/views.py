from datetime import datetime, timezone as dt_timezone
from functools import wraps

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework import serializers

from .forms import LibroForm
from .models import Libro, SesionUsuario

from drf_spectacular.utils import extend_schema


def _obtener_ip_cliente(request):
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def _registrar_sesion_jwt(request, usuario, refresh_token):
    exp_timestamp = refresh_token["exp"]
    expira_en = datetime.fromtimestamp(exp_timestamp, tz=dt_timezone.utc)
    jti_refresh = str(refresh_token.get("jti", ""))
    user_agent = request.META.get("HTTP_USER_AGENT", "")[:255]
    ip_address = _obtener_ip_cliente(request)

    sesion = SesionUsuario.objects.create(
        usuario=usuario,
        jti_refresh=jti_refresh,
        user_agent=user_agent,
        ip_address=ip_address,
        activa=True,
        expira_en=expira_en,
    )
    return sesion


def _sesion_jwt_valida(request):
    """Valida que exista al menos una sesión JWT activa y no expirada para el usuario."""
    if not request.user or not request.user.is_authenticated:
        return False

    # Si no se está autenticando por JWT (ej. sesión web o TokenAuthentication), se permite el flujo normal
    auth_header = request.META.get("HTTP_AUTHORIZATION", "")
    if not auth_header.startswith("Bearer "):
        return True

    ahora = timezone.now()
    return SesionUsuario.objects.filter(
        usuario=request.user,
        activa=True,
        expira_en__gt=ahora,
    ).exists()


def login_requerido_libreria(view_func):
    """Decorador personalizado con functools.wraps para proteger vistas HTML."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if request.user.is_authenticated:
            return view_func(request, *args, **kwargs)

        auth_header = request.META.get("HTTP_AUTHORIZATION", "")
        if auth_header.startswith("Bearer ") and len(auth_header.split(" ")) == 2:
            return view_func(request, *args, **kwargs)

        messages.warning(request, "Debes iniciar sesión para acceder a esta función.")
        login_url = reverse("login_pagina")
        return redirect(f"{login_url}?next={request.path}")

    return _wrapped_view


def inicio(request):
    libros = Libro.objects.all()
    return render(request, "libreria_db/inicio.html", {"libros": libros})


@login_requerido_libreria
def crear_libro(request):
    if request.method == "POST":
        form = LibroForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect("inicio")
    else:
        form = LibroForm()
    return render(request, "libreria_db/crear.html", {"form": form})


def detalle_libro(request, id):
    libro = get_object_or_404(Libro, id=id)
    return render(request, "libreria_db/detalle.html", {"libro": libro})


@login_requerido_libreria
def editar_libro(request, id):
    libro = get_object_or_404(Libro, id=id)
    if request.method == "POST":
        form = LibroForm(request.POST, instance=libro)
        if form.is_valid():
            form.save()
            return redirect("inicio")
    else:
        form = LibroForm(instance=libro)
    return render(request, "libreria_db/editar.html", {"form": form, "libro": libro})


@login_requerido_libreria
def eliminar_libro(request, id):
    libro = get_object_or_404(Libro, id=id)
    if request.method == "POST":
        libro.delete()
        return redirect("inicio")
    return render(request, "libreria_db/eliminar.html", {"libro": libro})


def login_pagina(request):
    if request.method == "POST":
        username = request.POST.get("username")
        password = request.POST.get("password")

        usuario = authenticate(request, username=username, password=password)

        if usuario is not None:
            login(request, usuario)
            refresh = RefreshToken.for_user(usuario)
            sesion = _registrar_sesion_jwt(request, usuario, refresh)

            request.session["jwt_access"] = str(refresh.access_token)
            request.session["jwt_refresh"] = str(refresh)
            request.session["sesion_token_id"] = sesion.token_id

            next_url = request.POST.get("next") or request.GET.get("next") or "inicio"
            return redirect(next_url)
        else:
            return render(request, "libreria_db/login.html", {"error": True})

    return render(request, "libreria_db/login.html")


class LoginRequestSerializer(serializers.Serializer):
  username = serializers.CharField()
  password = serializers.CharField()

class LoginApiView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(request=LoginRequestSerializer)
    def post(self, request):
        username = request.data.get("username")
        password = request.data.get("password")
        usuario = authenticate(username=username, password=password)

        if usuario is not None:
            refresh = RefreshToken.for_user(usuario)
            sesion = _registrar_sesion_jwt(request, usuario, refresh)

            return Response({
                "mensaje": "Autenticacion Correcta",
                "usuario": usuario.username,
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                "sesion_id": sesion.token_id,
            }, status=status.HTTP_200_OK)

        return Response({
            "error": "usuario o contraseña incorrectos"
        }, status=status.HTTP_401_UNAUTHORIZED)

class RefreshRequestSerializer(serializers.Serializer):
  refresh = serializers.CharField()

class RefreshTokenApiView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(request=RefreshRequestSerializer)
    def post(self, request):
        refresh_token_str = request.data.get("refresh")
        if not refresh_token_str:
            return Response({
                "error": "Debes enviar el campo 'refresh'"
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            refresh = RefreshToken(refresh_token_str)
            jti_actual = str(refresh.get("jti", ""))

            sesion = SesionUsuario.objects.filter(
                jti_refresh=jti_actual,
                activa=True,
                expira_en__gt=timezone.now()
            ).first()

            if not sesion:
                return Response({
                    "error": "La sesión asociada al refresh token está revocada o expirada"
                }, status=status.HTTP_401_UNAUTHORIZED)

            nuevo_access = str(refresh.access_token)
            data = {"access": nuevo_access}

            # Si ROTATE_REFRESH_TOKENS está activado en settings.py
            if hasattr(refresh, "set_jti"):
                refresh.set_jti()
                refresh.set_exp()
                sesion.jti_refresh = str(refresh.get("jti", ""))
                sesion.expira_en = datetime.fromtimestamp(refresh["exp"], tz=dt_timezone.utc)
                sesion.save(update_fields=["jti_refresh", "expira_en"])
                data["refresh"] = str(refresh)

            return Response(data, status=status.HTTP_200_OK)

        except TokenError:
            return Response({
                "error": "Refresh token inválido o vencido"
            }, status=status.HTTP_401_UNAUTHORIZED)


class LogoutRevocarSesionView(APIView):
    authentication_classes = [JWTAuthentication, TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        sesion_id = request.data.get("sesion_id") or request.session.get("sesion_token_id")
        refresh_str = request.data.get("refresh")
        ahora = timezone.now()
        revocadas = 0

        if sesion_id:
            revocadas = SesionUsuario.objects.filter(
                usuario=request.user,
                token_id=sesion_id,
                activa=True
            ).update(activa=False, revocada_en=ahora)
        elif refresh_str:
            try:
                token = RefreshToken(refresh_str)
                jti = str(token.get("jti", ""))
                revocadas = SesionUsuario.objects.filter(
                    usuario=request.user,
                    jti_refresh=jti,
                    activa=True
                ).update(activa=False, revocada_en=ahora)
            except TokenError:
                pass
        else:
            # Si no se especifica una sesión concreta, revoca las sesiones activas del usuario
            revocadas = SesionUsuario.objects.filter(
                usuario=request.user,
                activa=True
            ).update(activa=False, revocada_en=ahora)

        logout(request)
        return Response({
            "mensaje": "Sesión cerrada y revocada correctamente",
            "sesiones_revocadas": revocadas
        }, status=status.HTTP_200_OK)

class LibroRequestSerializer(serializers.Serializer):
  titulo = serializers.CharField()
  autor = serializers.CharField()
  descripcion = serializers.CharField(required=False, allow_blank=True)
  disponible = serializers.BooleanField(required=False, default=True)

class librosApiView(APIView):
    authentication_classes = [JWTAuthentication, TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _sesion_jwt_valida(request):
            return Response({
                "error": "Sesión JWT revocada o expirada"
            }, status=status.HTTP_401_UNAUTHORIZED)

        libros = Libro.objects.all()
        datos = []
        for libro in libros:
            datos.append({
                "id": libro.id,
                "titulo": libro.titulo,
                "autor": libro.autor,
                "descripcion": libro.descripcion,
                "disponible": libro.disponible
            })
        return Response(datos, status=status.HTTP_200_OK)

    @extend_schema(request=LibroRequestSerializer)
    def post(self, request):
        if not _sesion_jwt_valida(request):
            return Response({
                "error": "Sesión JWT revocada o expirada"
            }, status=status.HTTP_401_UNAUTHORIZED)

        titulo = request.data.get("titulo")
        autor = request.data.get("autor")
        descripcion = request.data.get("descripcion", "")
        disponible = request.data.get("disponible", True)

        if not titulo or not autor:
            return Response({"error": "Título y autor son obligatorios"}, status=status.HTTP_400_BAD_REQUEST)

        libro = Libro.objects.create(
            titulo=titulo,
            autor=autor,
            descripcion=descripcion,
            disponible=disponible
        )
        return Response({
            "mensaje": "Libro creado correctamente",
            "id": libro.id
        }, status=status.HTTP_201_CREATED)


class LibroDetalleApiView(APIView):
    authentication_classes = [JWTAuthentication, TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request, id):
        if not _sesion_jwt_valida(request):
            return Response({
                "error": "Sesión JWT revocada o expirada"
            }, status=status.HTTP_401_UNAUTHORIZED)

        libro = get_object_or_404(Libro, id=id)
        return Response({
            "id": libro.id,
            "titulo": libro.titulo,
            "autor": libro.autor,
            "descripcion": libro.descripcion,
            "disponible": libro.disponible
        }, status=status.HTTP_200_OK)

    @extend_schema(request=LibroRequestSerializer)
    def put(self, request, id):
        if not _sesion_jwt_valida(request):
            return Response({
                "error": "Sesión JWT revocada o expirada"
            }, status=status.HTTP_401_UNAUTHORIZED)

        libro = get_object_or_404(Libro, id=id)
        titulo = request.data.get("titulo")
        autor = request.data.get("autor")
        descripcion = request.data.get("descripcion")
        disponible = request.data.get("disponible")

        if titulo is None or autor is None or disponible is None:
            return Response({
                "error": "Debes enviar todos los campos obligatorios"
            }, status=status.HTTP_400_BAD_REQUEST)

        libro.titulo = titulo
        libro.autor = autor
        libro.descripcion = descripcion
        libro.disponible = disponible
        libro.save()

        return Response({
            "mensaje": "Libro actualizado correctamente",
            "id": libro.id,
            "titulo": libro.titulo,
            "autor": libro.autor,
            "descripcion": libro.descripcion,
            "disponible": libro.disponible
        }, status=status.HTTP_200_OK)

    def delete(self, request, id):
        if not _sesion_jwt_valida(request):
            return Response({
                "error": "Sesión JWT revocada o expirada"
            }, status=status.HTTP_401_UNAUTHORIZED)

        libro = get_object_or_404(Libro, id=id)
        libro.delete()
        return Response({
            "mensaje": "Libro eliminado correctamente"
        }, status=status.HTTP_204_NO_CONTENT)