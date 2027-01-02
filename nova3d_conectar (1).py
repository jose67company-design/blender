"""Conecta Nova3D con tu servidor de Render. Abrir en Scripting y Run Script."""
import contextlib
import io
import json
import os
import queue
import secrets
import ssl
import threading
import time
import traceback
import urllib.request

import bpy

SERVIDOR = "https://blender-2.onrender.com"
ordenes = queue.Queue()
estado = {"parar": None, "texto": "Desconectado"}


def pedir(ruta, datos=None):
    contexto = ssl.create_default_context()
    try:
        import certifi
        contexto.load_verify_locations(certifi.where())
    except ImportError:
        pass
    cuerpo = json.dumps(datos).encode() if datos else None
    solicitud = urllib.request.Request(SERVIDOR + ruta, data=cuerpo,
                                       headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(solicitud, timeout=90, context=contexto) as r:
        texto = r.read()
        return json.loads(texto) if texto else None


def escuchar(clave, parar):
    estado["texto"] = "Conectando (puede tardar 1 minuto)"
    while not parar.is_set():
        try:
            pedir("/")
            estado["texto"] = "Conectado"
            orden = pedir("/poll/" + clave)
            estado["texto"] = "Conectado"
            if orden and not parar.is_set():
                ordenes.put((clave, orden))
        except Exception as e:
            estado["texto"] = "Error: %s" % e
            time.sleep(5)


def hacer(nombre, args):
    if nombre == "ver_escena":
        return "\n".join(
            "%s (%s) en %s" % (o.name, o.type, [round(v, 2) for v in o.location])
            for o in bpy.context.scene.objects) or "Escena vacia"
    if nombre == "ejecutar_python":
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            exec(args["codigo"], {"bpy": bpy, "__name__": "__main__"})
        bpy.ops.ed.undo_push(message="Claude")
        return salida.getvalue() or "Listo"
    raise ValueError("Herramienta desconocida")


def procesar():
    while not ordenes.empty():
        clave, orden = ordenes.get()
        respuesta = {"id": orden["id"]}
        try:
            respuesta["texto"] = hacer(orden["nombre"], orden["args"])
        except Exception:
            respuesta.update(texto=traceback.format_exc(), error=True)
        try:
            pedir("/result/" + clave, respuesta)
        except Exception:
            traceback.print_exc()
    return 0.3 if estado["parar"] else None


def archivo_clave():
    return os.path.join(bpy.utils.user_resource("CONFIG", create=True), "nova3d_clave.txt")


def leer_clave(nueva=False):
    if not nueva:
        if estado.get("clave"):
            return estado["clave"]
        try:
            with open(archivo_clave()) as f:
                clave = f.read().strip()
            if len(clave) >= 32:
                estado["clave"] = clave
                return clave
        except OSError:
            pass
    estado["clave"] = secrets.token_urlsafe(24)
    with open(archivo_clave(), "w") as f:
        f.write(estado["clave"])
    return estado["clave"]


def desconectar():
    if estado["parar"]:
        estado["parar"].set()
    estado.update(parar=None, texto="Desconectado")


class N3D_OT_conectar(bpy.types.Operator):
    bl_idname = "nova3d.conectar"
    bl_label = "Conectar / desconectar"

    def execute(self, context):
        if estado["parar"]:
            desconectar()
            return {"FINISHED"}
        if not bpy.app.online_access:
            self.report({"ERROR"}, "Marca primero Permitir internet")
            return {"CANCELLED"}
        estado["parar"] = threading.Event()
        threading.Thread(target=escuchar, args=(leer_clave(), estado["parar"]),
                         daemon=True).start()
        if not bpy.app.timers.is_registered(procesar):
            bpy.app.timers.register(procesar, persistent=True)
        return {"FINISHED"}


class N3D_OT_url(bpy.types.Operator):
    bl_idname = "nova3d.url_claude"
    bl_label = "Copiar URL"
    solo_clave: bpy.props.BoolProperty()

    def execute(self, context):
        clave = leer_clave()
        context.window_manager.clipboard = (
            clave if self.solo_clave else SERVIDOR + "/mcp/" + clave)
        self.report({"INFO"}, "Copiado. No lo compartas")
        return {"FINISHED"}


class N3D_OT_nueva(bpy.types.Operator):
    bl_idname = "nova3d.nueva_clave"
    bl_label = "Generar otra URL y clave"

    def execute(self, context):
        desconectar()
        leer_clave(nueva=True)
        self.report({"INFO"}, "Lista. Conecta y actualiza la URL en tu IA")
        return {"FINISHED"}


class N3D_OT_mcp(bpy.types.Operator):
    bl_idname = "nova3d.mcp"
    bl_label = "MCP Panel"

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=480)

    def execute(self, context):
        return {"FINISHED"}

    def draw(self, context):
        col = self.layout.column()
        clave = leer_clave()
        oculta = clave[:6] + "\u2022" * 12

        col.label(text="URL")
        col.box().label(text=SERVIDOR.replace("https://", "") + "/mcp/" + clave[:6] + "...")
        fila = col.row()
        fila.operator("nova3d.url_claude", text="COPY").solo_clave = False
        fila.operator("nova3d.nueva_clave", text="NEW URL")

        col.separator()
        col.label(text="Clave")
        col.box().label(text=oculta)
        fila = col.row()
        fila.operator("nova3d.url_claude", text="COPY").solo_clave = True
        fila.operator("nova3d.nueva_clave", text="NEW URL")

        col.separator()
        col.prop(context.preferences.system, "use_online_access", text="Permitir internet")
        encendido = estado["parar"] is not None
        col.operator("nova3d.conectar",
                     text="Desconectar" if encendido else "Conectar")
        conectado = encendido and estado["texto"] == "Conectado"
        col.label(text=estado["texto"][:60] if encendido else "No conectado",
                  icon="CHECKMARK" if conectado else "X")


def boton(self, context):
    if context.region.alignment != "RIGHT":
        self.layout.operator("nova3d.mcp", icon="PLUGIN")


for clase in (N3D_OT_conectar, N3D_OT_url, N3D_OT_nueva, N3D_OT_mcp):
    bpy.utils.register_class(clase)
bpy.types.TOPBAR_HT_upper_bar.append(boton)


# --- Controles Nova3D: clic derecho + WASD ---
from mathutils import Euler, Vector

DIRECCIONES = {"W": (0, 0, -1), "S": (0, 0, 1), "A": (-1, 0, 0),
               "D": (1, 0, 0), "E": (0, 1, 0), "Q": (0, -1, 0)}


class N3D_OT_volar(bpy.types.Operator):
    bl_idname = "nova3d.volar"
    bl_label = "Volar con WASD"

    def invoke(self, context, event):
        if not context.region_data or context.region.type != "WINDOW":
            return {"PASS_THROUGH"}
        self.teclas = set()
        self.usado = False
        self.recorrido = 0
        wm = context.window_manager
        self.reloj = wm.event_timer_add(1 / 60, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        vista = context.region_data
        if event.type in {"RIGHTMOUSE", "ESC", "WINDOW_DEACTIVATE"} and (
                event.value != "PRESS" or event.type != "RIGHTMOUSE"):
            context.window_manager.event_timer_remove(self.reloj)
            if not self.usado and event.type == "RIGHTMOUSE":
                menu = {"OBJECT": "VIEW3D_MT_object_context_menu",
                        "EDIT_MESH": "VIEW3D_MT_edit_mesh_context_menu"}.get(context.mode)
                if menu:
                    bpy.ops.wm.call_menu(name=menu)
            return {"FINISHED"}
        if event.type in DIRECCIONES:
            if event.value == "PRESS":
                self.teclas.add(event.type)
                self.empezar(vista)
            elif event.value == "RELEASE":
                self.teclas.discard(event.type)
        elif event.type == "MOUSEMOVE":
            dx = event.mouse_x - event.mouse_prev_x
            dy = event.mouse_y - event.mouse_prev_y
            self.recorrido += abs(dx) + abs(dy)
            if self.recorrido > 10:
                self.empezar(vista)
                ojo = vista.view_location + vista.view_rotation @ Vector(
                    (0, 0, vista.view_distance))
                giro = vista.view_rotation.to_euler()
                giro = Euler((max(0.01, min(3.13, giro.x + dy * 0.004)), 0,
                              giro.z - dx * 0.004))
                vista.view_rotation = giro.to_quaternion()
                vista.view_location = ojo - vista.view_rotation @ Vector(
                    (0, 0, vista.view_distance))
        elif event.type == "TIMER" and self.teclas:
            paso = Vector((0, 0, 0))
            for t in self.teclas:
                paso += Vector(DIRECCIONES[t])
            rapidez = max(vista.view_distance, 2) * (0.03 if event.shift else 0.012)
            vista.view_location += vista.view_rotation @ paso * rapidez
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def empezar(self, vista):
        self.usado = True
        if vista.view_perspective != "PERSP":
            vista.view_perspective = "PERSP"


bpy.utils.register_class(N3D_OT_volar)
atajos = bpy.context.window_manager.keyconfigs.addon
if atajos:
    for nombre in ("Object Mode", "Mesh"):
        km = atajos.keymaps.new(name=nombre, space_type="EMPTY")
        km.keymap_items.new("nova3d.volar", "RIGHTMOUSE", "PRESS")


# --- Logo Nova3D en la barra superior ---
import base64
import os
import bpy.utils.previews

LOGO = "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"
ruta = os.path.join(bpy.app.tempdir, "nova3d_logo.png")
with open(ruta, "wb") as f:
    f.write(base64.b64decode(LOGO))
iconos = bpy.utils.previews.new()
iconos.load("nova", ruta, "IMAGE")


def menus_nova(self, context):
    layout = self.layout
    if context.area.show_menus:
        layout.menu("TOPBAR_MT_blender", text="", icon_value=iconos["nova"].icon_id)
    else:
        layout.menu("TOPBAR_MT_blender", text="Nova3D")
    layout.menu("TOPBAR_MT_file")
    layout.menu("TOPBAR_MT_edit")
    layout.menu("TOPBAR_MT_render")
    layout.menu("TOPBAR_MT_window")
    layout.menu("TOPBAR_MT_help")


bpy.types.TOPBAR_MT_editor_menus.draw = menus_nova


# --- Ajuste automatico segun el dispositivo ---
def memoria_gb():
    try:
        with open("/proc/meminfo") as f:
            return int(f.readline().split()[1]) / 1024 / 1024
    except (OSError, ValueError, IndexError):
        return 4


def poner(objeto, nombre, valor):
    try:
        setattr(objeto, nombre, valor)
    except (AttributeError, TypeError, ValueError):
        pass


def ajustar_rendimiento():
    # Modo ligero para todos los equipos
    sistema = bpy.context.preferences.system
    poner(sistema, "viewport_aa", "OFF")
    poner(sistema, "anisotropic_filter", "FILTER_0")
    poner(sistema, "gl_texture_limit",
          "CLAMP_1024" if memoria_gb() < 10 else "CLAMP_2048")
    poner(bpy.context.preferences.edit, "undo_steps", 16)
    poner(bpy.context.preferences.edit, "undo_memory_limit", 256)
    for escena in bpy.data.scenes:
        poner(escena.eevee, "taa_samples", 4)


def ajustar_interfaz():
    # Solo la primera vez, para respetar lo que cambie cada persona
    marca = os.path.join(bpy.utils.user_resource("CONFIG", create=True),
                         "nova3d_interfaz_v3")
    ventanas = bpy.context.window_manager.windows
    if os.path.exists(marca) or not ventanas:
        return
    vista = bpy.context.preferences.view
    vertical = ventanas[0].height > ventanas[0].width
    poner(vista, "ui_scale", 0.72 if vertical else 0.85)
    if os.path.exists("/system/fonts/Roboto-Regular.ttf"):
        poner(vista, "font_path_ui", "/system/fonts/Roboto-Regular.ttf")
    open(marca, "w").close()


def arrancar_ajustes():
    ajustar_rendimiento()
    ajustar_interfaz()


bpy.app.timers.register(arrancar_ajustes, first_interval=0.5)


# --- Acerca de Nova3D ---
class N3D_OT_acerca(bpy.types.Operator):
    bl_idname = "nova3d.acerca"
    bl_label = "Acerca de Nova3D"

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=320)

    def execute(self, context):
        return {"FINISHED"}

    def draw(self, context):
        col = self.layout.column()
        col.template_icon(icon_value=iconos["nova"].icon_id, scale=6)
        col.label(text="Nova3D")
        col.label(text="Basado en Blender " + bpy.app.version_string)
        col.label(text="Proyecto no oficial, software libre (GPL)")
        for texto, url in (
                ("Codigo de Nova3D", "https://github.com/jose67company-design/Nova3D"),
                ("Licencia", "https://www.gnu.org/licenses/gpl-3.0.html"),
                ("Creditos de Blender", "https://www.blender.org/about/credits/")):
            col.operator("wm.url_open", text=texto).url = url


def menu_nova(self, context):
    layout = self.layout
    layout.operator("wm.splash", text="Pantalla de bienvenida")
    layout.operator("nova3d.acerca")
    layout.separator()
    layout.menu("TOPBAR_MT_blender_system", text="Sistema")


bpy.utils.register_class(N3D_OT_acerca)
bpy.types.TOPBAR_MT_blender.draw = menu_nova
