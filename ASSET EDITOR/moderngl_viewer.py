from __future__ import annotations

import json
import math
import sys
from pathlib import Path

try:
    import glfw
    import moderngl
    import numpy as np
except ImportError as exc:
    raise SystemExit(
        "ModernGL viewer requires moderngl, glfw and numpy. "
        'Install with: python -m pip install -r "ASSET EDITOR/requirements.txt"'
    ) from exc


VERTEX_SHADER = """
#version 330
in vec3 in_position;
in vec3 in_color;
uniform mat4 mvp;
out vec3 vertex_color;
void main() {
    gl_Position = mvp * vec4(in_position, 1.0);
    vertex_color = in_color;
}
"""

FRAGMENT_SHADER = """
#version 330
in vec3 vertex_color;
out vec4 frag_color;
void main() {
    frag_color = vec4(vertex_color, 1.0);
}
"""


def normalize(vector):
    length = float(np.linalg.norm(vector))
    return vector / length if length > 1e-8 else vector


def perspective(fov, aspect, near, far):
    f = 1.0 / math.tan(fov / 2.0)
    matrix = np.zeros((4, 4), dtype=np.float32)
    matrix[0, 0] = f / max(aspect, 1e-6)
    matrix[1, 1] = f
    matrix[2, 2] = (far + near) / (near - far)
    matrix[2, 3] = 2.0 * far * near / (near - far)
    matrix[3, 2] = -1.0
    return matrix


def look_at(eye, target, up):
    forward = normalize(target - eye)
    side = normalize(np.cross(forward, up))
    vertical = np.cross(side, forward)
    matrix = np.identity(4, dtype=np.float32)
    matrix[0, :3] = side
    matrix[1, :3] = vertical
    matrix[2, :3] = -forward
    matrix[0, 3] = -float(np.dot(side, eye))
    matrix[1, 3] = -float(np.dot(vertical, eye))
    matrix[2, 3] = float(np.dot(forward, eye))
    return matrix


def armor_color(value, minimum, maximum):
    stops = (
        (58.0 / 255.0, 166.0 / 255.0, 161.0 / 255.0),
        (200.0 / 255.0, 177.0 / 255.0, 80.0 / 255.0),
        (205.0 / 255.0, 101.0 / 255.0, 83.0 / 255.0),
    )
    ratio = 0.5 if maximum <= minimum else max(
        0.0, min(1.0, (float(value) - minimum) / (maximum - minimum))
    )
    scaled = ratio * 2.0
    index = min(1, int(scaled))
    local = scaled - index
    return tuple(
        stops[index][axis] + (stops[index + 1][axis] - stops[index][axis]) * local
        for axis in range(3)
    )


def load_scene(path: Path):
    payload = json.loads(path.read_text(encoding="utf-8"))
    triangles = payload.get("triangles") or []
    materials = payload.get("materials") or []
    armor = {
        str(material.get("name")): float(material.get("armor") or 0)
        for material in materials
    }
    values = list(armor.values()) or [0.0]
    minimum = min(values)
    maximum = max(values)

    source_vertices = [
        np.asarray(point, dtype=np.float32)
        for triangle in triangles
        for point in triangle.get("points", [])
    ]
    if not source_vertices:
        raise ValueError("The collision mesh contains no triangles.")

    minimum_bound = np.min(np.stack(source_vertices), axis=0)
    maximum_bound = np.max(np.stack(source_vertices), axis=0)
    center = (minimum_bound + maximum_bound) * 0.5
    extent = float(np.max(maximum_bound - minimum_bound))
    if extent <= 1e-6:
        extent = 1.0

    vertices = []
    for triangle in triangles:
        color = armor_color(armor.get(str(triangle.get("material")), 0.0), minimum, maximum)
        for point in triangle.get("points", []):
            normalized = (np.asarray(point, dtype=np.float32) - center) / extent * 2.0
            vertices.extend((*normalized.tolist(), *color))
    vertex_buffer = np.asarray(vertices, dtype=np.float32)
    return payload, vertex_buffer, extent, armor


class Viewer:
    def __init__(self, path: Path):
        self.payload, self.vertices, self.extent, self.armor = load_scene(path)
        self.yaw = -0.55
        self.pitch = 0.32
        self.distance = 3.7
        self.dragging = False
        self.last_cursor = (0.0, 0.0)
        self.width = 1200
        self.height = 820
        self.window = None

    def initialize(self):
        if not glfw.init():
            raise RuntimeError("GLFW could not initialize. Check the desktop OpenGL driver.")
        glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
        glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
        glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)
        glfw.window_hint(glfw.SAMPLES, 4)
        self.window = glfw.create_window(
            self.width, self.height, "Wot Asset Editor · Collision viewer", None, None
        )
        if not self.window:
            glfw.terminate()
            raise RuntimeError("Could not create an OpenGL 3.3 window.")
        glfw.make_context_current(self.window)
        glfw.swap_interval(1)
        glfw.set_window_size_callback(self.window, self.on_resize)
        glfw.set_mouse_button_callback(self.window, self.on_mouse_button)
        glfw.set_cursor_pos_callback(self.window, self.on_cursor)
        glfw.set_scroll_callback(self.window, self.on_scroll)
        glfw.set_key_callback(self.window, self.on_key)

        self.context = moderngl.create_context()
        self.context.enable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
        self.context.front_face = "ccw"
        self.program = self.context.program(
            vertex_shader=VERTEX_SHADER, fragment_shader=FRAGMENT_SHADER
        )
        self.buffer = self.context.buffer(self.vertices.tobytes())
        self.vertex_array = self.context.vertex_array(
            self.program,
            [(self.buffer, "3f 3f", "in_position", "in_color")],
        )
        self.program["mvp"].write(np.identity(4, dtype=np.float32).T.tobytes())
        self.update_title()

    def update_title(self):
        title = "Wot Asset Editor · Collision"
        if self.armor:
            labels = " | ".join(
                f"{name}: {value:g} mm" for name, value in list(self.armor.items())[:5]
            )
            title += " · " + labels
        glfw.set_window_title(self.window, title)

    def on_resize(self, _window, width, height):
        self.width = max(1, width)
        self.height = max(1, height)
        self.context.viewport = (0, 0, self.width, self.height)

    def on_mouse_button(self, _window, button, action, _mods):
        if button == glfw.MOUSE_BUTTON_LEFT:
            self.dragging = action == glfw.PRESS
            if self.dragging:
                self.last_cursor = glfw.get_cursor_pos(self.window)

    def on_cursor(self, _window, x, y):
        if not self.dragging:
            return
        previous_x, previous_y = self.last_cursor
        self.yaw += (x - previous_x) * 0.008
        self.pitch += (y - previous_y) * 0.008
        self.pitch = max(-1.35, min(1.35, self.pitch))
        self.last_cursor = (x, y)

    def on_scroll(self, _window, _x, y):
        self.distance *= 0.90 if y > 0 else 1.10
        self.distance = max(1.4, min(16.0, self.distance))

    def on_key(self, window, key, _scan, action, _mods):
        if key == glfw.KEY_ESCAPE and action == glfw.PRESS:
            glfw.set_window_should_close(window, True)
        if key == glfw.KEY_R and action == glfw.PRESS:
            self.yaw, self.pitch, self.distance = -0.55, 0.32, 3.7

    def render(self):
        self.context.viewport = (0, 0, self.width, self.height)
        self.context.clear(0.055, 0.075, 0.095, 1.0, depth=1.0)
        aspect = self.width / max(1, self.height)
        eye = np.array([
            math.cos(self.pitch) * math.sin(self.yaw) * self.distance,
            math.sin(self.pitch) * self.distance,
            math.cos(self.pitch) * math.cos(self.yaw) * self.distance,
        ], dtype=np.float32)
        view = look_at(eye, np.zeros(3, dtype=np.float32), np.array([0, 1, 0], dtype=np.float32))
        projection = perspective(math.radians(42), aspect, 0.05, 80.0)
        self.program["mvp"].write((projection @ view).astype(np.float32).T.tobytes())
        self.vertex_array.render(mode=moderngl.TRIANGLES)
        glfw.swap_buffers(self.window)

    def run(self):
        self.initialize()
        try:
            while not glfw.window_should_close(self.window):
                glfw.poll_events()
                self.render()
        finally:
            self.vertex_array.release()
            self.buffer.release()
            self.program.release()
            self.context.release()
            glfw.destroy_window(self.window)
            glfw.terminate()


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: moderngl_viewer.py <collision-preview.json>")
    path = Path(sys.argv[1]).resolve()
    if not path.is_file():
        raise SystemExit(f"Preview file not found: {path}")
    Viewer(path).run()


if __name__ == "__main__":
    main()
