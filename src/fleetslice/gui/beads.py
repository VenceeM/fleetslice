"""Printed lines drawn as they come out: rounded beads of their real width and layer height.

One small cross-section is drawn once per line by the graphics card (instancing), so millions
of lines cost 44 bytes each. A line's z is the top of its bead, as in G-code.
"""

import ctypes

import numpy as np
import pyqtgraph.opengl as gl
from OpenGL import GL
from OpenGL.GL import shaders
from PySide6.QtGui import QOpenGLContext

FIELDS = 11  # start xyz, end xyz, width, height, red green blue

# Half a rounded rectangle, seen along the line: across (of width), down (of height), normal.
_SECTION = (
    (-0.36, -1.0, -0.6, -0.8), (-0.50, -0.55, -1.0, 0.0), (-0.34, -0.06, -0.5, 0.87),
    (0.0, 0.0, 0.0, 1.0), (0.34, -0.06, 0.5, 0.87), (0.50, -0.55, 1.0, 0.0),
    (0.36, -1.0, 0.6, -0.8),
)


def _template() -> np.ndarray:
    """Triangles of one bead: end (0 or 1), across, down, normal across, normal up."""
    found = []
    for a, b in zip(_SECTION, _SECTION[1:], strict=False):
        for end, point in ((0, a), (1, a), (1, b), (0, a), (1, b), (0, b)):
            found.append((end, *point))
    return np.array(found, np.float32)


_TEMPLATE = _template()

_VERTEX = """
#version 330 compatibility
layout(location = 0) in vec3 shape;    // end, across, down
layout(location = 1) in vec2 lean;     // normal: across, up
layout(location = 2) in vec3 start;
layout(location = 3) in vec3 finish;
layout(location = 4) in vec2 size;     // width, height
layout(location = 5) in vec3 colour;
uniform mat4 mvp;
out vec3 normal;
out vec3 place;
out vec3 paint;
void main() {
    vec2 run = finish.xy - start.xy;
    float length_ = length(run);
    vec2 along = length_ > 1e-5 ? run / length_ : vec2(1.0, 0.0);
    vec2 side = vec2(-along.y, along.x);
    // Each end reaches a little further, so that corners close.
    vec3 at = shape.x < 0.5 ? start : finish;
    at.xy += along * (shape.x < 0.5 ? -0.25 : 0.25) * size.x;
    at.xy += side * shape.y * size.x;
    at.z += shape.z * size.y;
    normal = vec3(side * lean.x, lean.y);
    place = at;
    // A shade of difference between neighbouring lines, as real plastic has.
    float grain = fract(sin(dot(start, vec3(12.99, 78.23, 37.72))) * 43758.55);
    paint = colour * (0.96 + 0.08 * grain);
    gl_Position = mvp * vec4(at, 1.0);
}
"""

_FRAGMENT = """
#version 330 compatibility
in vec3 normal;
in vec3 place;
in vec3 paint;
uniform vec3 eye;
void main() {
    vec3 n = normalize(normal);
    vec3 key = normalize(vec3(-0.45, -0.65, 0.62));
    vec3 fill = normalize(vec3(0.80, -0.20, 0.30));
    float light = 0.40 + 0.52 * max(dot(n, key), 0.0) + 0.20 * max(dot(n, fill), 0.0)
                  + 0.10 * max(n.z, 0.0);
    vec3 half_way = normalize(key + normalize(eye - place));
    float shine = 0.16 * pow(max(dot(n, half_way), 0.0), 28.0);
    gl_FragColor = vec4(paint * light + vec3(shine), 1.0);
}
"""

_programs: dict = {}  # one per graphics context


def instances(
    points: np.ndarray, widths: np.ndarray, heights: np.ndarray, colours: np.ndarray
) -> np.ndarray:
    """Pack lines, two points each, into rows of FIELDS."""
    rows = np.empty((len(widths), FIELDS), np.float32)
    rows[:, :6] = points.reshape(-1, 6)
    rows[:, 6], rows[:, 7], rows[:, 8:] = widths, heights, colours
    return rows


class Beads(gl.GLGraphicsItem.GLGraphicsItem):
    def __init__(self) -> None:
        super().__init__()
        self.rows = np.empty((0, FIELDS), np.float32)
        self._buffers: tuple[int, int] | None = None
        self._stale = True
        self.setGLOptions("opaque")

    def set_rows(self, rows: np.ndarray) -> None:
        self.rows, self._stale = rows, True
        self.update()

    def release(self) -> None:
        """Free the graphics memory. The view's context must be current."""
        if self._buffers:
            GL.glDeleteBuffers(2, np.array(self._buffers, np.uint32))
            self._buffers, self._stale = None, True

    def paint(self) -> None:
        if not len(self.rows):
            return
        self.setupGLState()
        context = QOpenGLContext.currentContext()
        program = _programs.get(context)
        if program is None:
            program = _programs[context] = shaders.compileProgram(
                shaders.compileShader(_VERTEX, GL.GL_VERTEX_SHADER),
                shaders.compileShader(_FRAGMENT, GL.GL_FRAGMENT_SHADER),
                validate=False,
            )
        if self._buffers is None:
            self._buffers = tuple(int(b) for b in GL.glGenBuffers(2))
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._buffers[0])
            GL.glBufferData(GL.GL_ARRAY_BUFFER, _TEMPLATE.nbytes, _TEMPLATE, GL.GL_STATIC_DRAW)
        template, lines = self._buffers
        if self._stale:
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, lines)
            GL.glBufferData(GL.GL_ARRAY_BUFFER, self.rows.nbytes, self.rows, GL.GL_DYNAMIC_DRAW)
            self._stale = False

        def attribute(index: int, count: int, stride: int, offset: int, divisor: int) -> None:
            GL.glEnableVertexAttribArray(index)
            GL.glVertexAttribPointer(index, count, GL.GL_FLOAT, False, stride * 4,
                                     ctypes.c_void_p(offset * 4))
            GL.glVertexAttribDivisor(index, divisor)

        GL.glUseProgram(program)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, template)
        attribute(0, 3, 5, 0, 0)
        attribute(1, 2, 5, 3, 0)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, lines)
        for index, count, offset in ((2, 3, 0), (3, 3, 3), (4, 2, 6), (5, 3, 8)):
            attribute(index, count, FIELDS, offset, 1)
        GL.glUniformMatrix4fv(GL.glGetUniformLocation(program, "mvp"), 1, False,
                              np.array(self.mvpMatrix().data(), np.float32))
        eye = self.transform().inverted()[0].map(self.view().cameraPosition())
        GL.glUniform3f(GL.glGetUniformLocation(program, "eye"), eye.x(), eye.y(), eye.z())
        GL.glDrawArraysInstanced(GL.GL_TRIANGLES, 0, len(_TEMPLATE), len(self.rows))
        # Leave things as the other items expect to find them.
        for index in range(6):
            GL.glVertexAttribDivisor(index, 0)
            GL.glDisableVertexAttribArray(index)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        GL.glUseProgram(0)
