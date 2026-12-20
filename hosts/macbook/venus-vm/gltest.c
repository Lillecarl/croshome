/* Headless GLES probe: each step draws into a 64x64 FBO and reads the
 * centre pixel back, so a black zink window splits into the one GL
 * feature that loses the draw. Surfaceless EGL: no compositor involved. */
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define W 64

static GLuint program(const char *vs, const char *fs)
{
   const char *src[2] = {vs, fs};
   GLenum type[2] = {GL_VERTEX_SHADER, GL_FRAGMENT_SHADER};
   GLuint p = glCreateProgram();
   for (int i = 0; i < 2; i++) {
      GLuint s = glCreateShader(type[i]);
      glShaderSource(s, 1, &src[i], NULL);
      glCompileShader(s);
      GLint ok;
      glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
      if (!ok) {
         char log[1024];
         glGetShaderInfoLog(s, sizeof(log), NULL, log);
         printf("compile failed: %s\n", log);
         exit(1);
      }
      glAttachShader(p, s);
   }
   glBindAttribLocation(p, 0, "pos");
   glLinkProgram(p);
   glUseProgram(p);
   return p;
}

static void check(const char *name, unsigned er, unsigned eg, unsigned eb)
{
   unsigned char px[4] = {0};
   glReadPixels(W / 2, W / 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, px);
   int ok = abs(px[0] - (int)er) < 8 && abs(px[1] - (int)eg) < 8 && abs(px[2] - (int)eb) < 8;
   printf("%-4s %-28s got %3u %3u %3u  want %3u %3u %3u  glError 0x%x\n", ok ? "PASS" : "FAIL",
          name, px[0], px[1], px[2], er, eg, eb, glGetError());
}

static const char *vs_const =
   "attribute vec4 pos;\n"
   "void main() { gl_Position = pos; }\n";
static const char *vs_mvp =
   "attribute vec4 pos;\n"
   "uniform mat4 mvp;\n"
   "void main() { gl_Position = mvp * pos; }\n";
static const char *fs_green =
   "precision mediump float;\n"
   "void main() { gl_FragColor = vec4(0.0, 1.0, 0.0, 1.0); }\n";
static const char *fs_uniform =
   "precision mediump float;\n"
   "uniform vec4 color;\n"
   "void main() { gl_FragColor = color; }\n";

static const GLfloat tri[] = {
   -3.0f, -1.0f, 0.5f, 1.0f,
    3.0f, -1.0f, 0.5f, 1.0f,
    0.0f,  3.0f, 0.5f, 1.0f,
};

static void clear_red(void)
{
   glClearColor(1, 0, 0, 1);
   glClearDepthf(1.0f);
   glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
}

/* One attribute per step in a format Chromium's Skia uses, all three vertices
 * alike, so any interpolation gives the same colour. Alpha scales the green:
 * a format without one must read as 1. */
static void format_step(const char *name, GLenum type, GLboolean norm, int size, const void *vertex,
                        size_t bytes, const char *interp, GLuint divisor)
{
   char vs[512], fs[512];
   snprintf(vs, sizeof(vs),
            "#version 300 es\nlayout(location=0) in vec4 pos;\nlayout(location=1) in vec4 attr;\n"
            "%s out vec4 c;\nvoid main() { c = attr; gl_Position = pos; }\n", interp);
   snprintf(fs, sizeof(fs),
            "#version 300 es\nprecision highp float;\n%s in vec4 c;\nout vec4 o;\n"
            "void main() { o = vec4(c.r, c.g * c.a, c.b, 1.0); }\n", interp);
   program(vs, fs);

   /* Two instances, the second on top. Only the element it must read holds
    * the colour; the others stay black. */
   unsigned char data[3 * 16] = {0};
   for (GLuint i = 0; i < 3; i++)
      for (size_t b = 0; b < bytes; b++)
         if (!divisor || i == 1 / divisor)
            data[i * bytes + b] = ((const unsigned char *)vertex)[b];

   GLuint vbo[2];
   glGenBuffers(2, vbo);
   glBindBuffer(GL_ARRAY_BUFFER, vbo[0]);
   glBufferData(GL_ARRAY_BUFFER, sizeof(tri), tri, GL_STATIC_DRAW);
   glEnableVertexAttribArray(0);
   glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, 0);
   glBindBuffer(GL_ARRAY_BUFFER, vbo[1]);
   glBufferData(GL_ARRAY_BUFFER, 3 * bytes, data, GL_STATIC_DRAW);
   glEnableVertexAttribArray(1);
   glVertexAttribPointer(1, size, type, norm, bytes, 0);
   glVertexAttribDivisor(1, divisor);
   clear_red();
   if (divisor)
      glDrawArraysInstanced(GL_TRIANGLES, 0, 3, 2);
   else
      glDrawArrays(GL_TRIANGLES, 0, 3);
   check(name, 0, 255, 0);
   glVertexAttribDivisor(1, 0);
   glDisableVertexAttribArray(1);
   glDeleteBuffers(2, vbo);
}

static void vertex_formats(void)
{
   static const GLfloat f32[] = {0, 1, 0, 1};
   static const GLubyte u8[] = {0, 255, 0, 255};
   static const GLbyte s8[] = {0, 127, 0, 127};
   static const GLushort u16[] = {0, 65535, 0, 65535}, u16raw[] = {0, 1, 0, 1};
   static const GLshort s16raw[] = {0, 1, 0, 1};
   static const GLushort f16[] = {0, 0x3c00, 0, 0x3c00};

   format_step("float4, smooth", GL_FLOAT, GL_FALSE, 4, f32, 16, "smooth", 0);
   format_step("float4, flat", GL_FLOAT, GL_FALSE, 4, f32, 16, "flat", 0);
   format_step("ubyte4 norm, smooth", GL_UNSIGNED_BYTE, GL_TRUE, 4, u8, 4, "smooth", 0);
   format_step("ubyte4 norm, flat", GL_UNSIGNED_BYTE, GL_TRUE, 4, u8, 4, "flat", 0);
   format_step("ushort4 norm", GL_UNSIGNED_SHORT, GL_TRUE, 4, u16, 8, "smooth", 0);
   format_step("ushort4", GL_UNSIGNED_SHORT, GL_FALSE, 4, u16raw, 8, "smooth", 0);
   format_step("short4", GL_SHORT, GL_FALSE, 4, s16raw, 8, "smooth", 0);
   format_step("half4", GL_HALF_FLOAT, GL_FALSE, 4, f16, 8, "smooth", 0);
   format_step("float3 in a vec4", GL_FLOAT, GL_FALSE, 3, f32, 12, "smooth", 0);
   format_step("ubyte2 norm in a vec4", GL_UNSIGNED_BYTE, GL_TRUE, 2, u8, 4, "smooth", 0);
   format_step("byte4 norm", GL_BYTE, GL_TRUE, 4, s8, 4, "smooth", 0);
   format_step("float4, divisor 1", GL_FLOAT, GL_FALSE, 4, f32, 16, "smooth", 1);
   format_step("float4, divisor 2", GL_FLOAT, GL_FALSE, 4, f32, 16, "smooth", 2);
   format_step("ubyte4 norm, divisor 1", GL_UNSIGNED_BYTE, GL_TRUE, 4, u8, 4, "flat", 1);
}

/* When set, webrender_step draws one instance, starting at this one. */
static GLuint base_instance;

/* Draws the covering triangle with the given shaders. Attribute 1, when the
 * vertex shader has one, is an ivec4 per instance; the second of two instances
 * must read {0, 1, 0, 1}. */
static void webrender_step(const char *name, const char *vs_body, const char *io, const char *fs_body,
                           int indexed)
{
   char vs[1024], fs[1024];
   snprintf(vs, sizeof(vs),
            "#version 300 es\nprecision highp float;\nprecision highp int;\n"
            "precision highp isampler2D;\nprecision highp sampler2D;\n"
            "layout(location=0) in vec4 pos;\nlayout(location=1) in ivec4 data;\n"
            "uniform sampler2D ftex;\nuniform isampler2D itex;\nuniform vec4 tint[2];\n"
            "%s out vec4 c;\nvoid main() { gl_Position = pos; vec4 d = vec4(data); %s }\n", io, vs_body);
   snprintf(fs, sizeof(fs),
            "#version 300 es\nprecision highp float;\nprecision highp sampler2D;\n"
            "uniform sampler2D ftex;\n%s in vec4 c;\nlayout(location=0) out vec4 o;\n"
            "void main() { %s }\n", io, fs_body);
   GLuint p = program(vs, fs);
   glUniform1i(glGetUniformLocation(p, "ftex"), 0);
   glUniform1i(glGetUniformLocation(p, "itex"), 1);
   static const GLfloat tint[] = {1, 0, 0, 1, 0, 1, 0, 1};
   glUniform4fv(glGetUniformLocation(p, "tint"), 2, tint);

   static const GLint inst[] = {1, 0, 0, 1, 0, 1, 0, 1};
   static const GLushort idx[] = {0, 1, 2};
   GLuint buf[3];
   glGenBuffers(3, buf);
   glBindBuffer(GL_ARRAY_BUFFER, buf[0]);
   glBufferData(GL_ARRAY_BUFFER, sizeof(tri), tri, GL_STATIC_DRAW);
   glEnableVertexAttribArray(0);
   glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, 0);
   glBindBuffer(GL_ARRAY_BUFFER, buf[1]);
   glBufferData(GL_ARRAY_BUFFER, sizeof(inst), inst, GL_STREAM_DRAW);
   glEnableVertexAttribArray(1);
   glVertexAttribIPointer(1, 4, GL_INT, 0, 0);
   glVertexAttribDivisor(1, 1);
   glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, buf[2]);
   glBufferData(GL_ELEMENT_ARRAY_BUFFER, sizeof(idx), idx, GL_STATIC_DRAW);
   clear_red();
   PFNGLDRAWELEMENTSINSTANCEDBASEINSTANCEEXTPROC draw_base =
      (void *)eglGetProcAddress("glDrawElementsInstancedBaseInstanceEXT");
   if (base_instance && !draw_base)
      printf("SKIP %s: no GL_EXT_base_instance\n", name);
   else if (base_instance)
      draw_base(GL_TRIANGLES, 3, GL_UNSIGNED_SHORT, 0, 1, base_instance);
   else if (indexed)
      glDrawElementsInstanced(GL_TRIANGLES, 3, GL_UNSIGNED_SHORT, 0, 2);
   else
      glDrawArraysInstanced(GL_TRIANGLES, 0, 3, 2);
   check(name, 0, 255, 0);
   glVertexAttribDivisor(1, 0);
   glDisableVertexAttribArray(1);
   glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, 0);
   glDeleteBuffers(3, buf);
}

/* Blits a 1x1 green texture over the whole target. Vulkan does the plain ones;
 * for the rest Mesa draws with a shader of its own, which samples through a
 * variable it names `sampler`, a type name in Metal. */
static void blits(void)
{
   static const struct {
      const char *name;
      GLenum internal, format;
   } src[] = {
      {"rgba8", GL_RGBA8, GL_RGBA},
      {"bgra8", GL_BGRA8_EXT, GL_BGRA_EXT},
      {"rgb8", GL_RGB8, GL_RGB},
      {"srgb8", GL_SRGB8_ALPHA8, GL_RGBA},
   };
   static const GLubyte green[] = {0, 255, 0, 255};
   GLint draw;
   glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &draw);
   glActiveTexture(GL_TEXTURE0);
   for (unsigned i = 0; i < sizeof(src) / sizeof(src[0]); i++) {
      for (int mode = 0; mode < 3; mode++) {
         static const char *modes[] = {"plain", "scissored", "mirrored"};
         char name[64];
         GLuint tex, fbo;
         snprintf(name, sizeof(name), "blit %s, %s", src[i].name, modes[mode]);
         glGenTextures(1, &tex);
         glBindTexture(GL_TEXTURE_2D, tex);
         glTexStorage2D(GL_TEXTURE_2D, 1, src[i].internal, 1, 1);
         glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, 1, 1, src[i].format, GL_UNSIGNED_BYTE, green);
         glGenFramebuffers(1, &fbo);
         glBindFramebuffer(GL_READ_FRAMEBUFFER, fbo);
         glFramebufferTexture2D(GL_READ_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0);
         clear_red();
         if (mode == 1) {
            glEnable(GL_SCISSOR_TEST);
            glScissor(W / 4, W / 4, W / 2, W / 2);
         }
         glBlitFramebuffer(0, 0, 1, 1, 0, mode == 2 ? W : 0, W, mode == 2 ? 0 : W, GL_COLOR_BUFFER_BIT, GL_NEAREST);
         glDisable(GL_SCISSOR_TEST);
         glBindFramebuffer(GL_FRAMEBUFFER, draw);
         check(name, 0, 255, 0);
         glDeleteFramebuffers(1, &fbo);
         glDeleteTextures(1, &tex);
      }
   }
}

/* Eight vertex buffers and a uniform array: the host's own buffers must move
 * out of their way. */
static void many_vertex_buffers(void)
{
   static const GLfloat part[] = {0, 1.0f / 7, 0, 1, 0, 1.0f / 7, 0, 1, 0, 1.0f / 7, 0, 1};
   static const GLfloat tint[] = {1, 0, 0, 1, 1, 1, 1, 1};
   GLuint buf[8];
   GLuint p = program("#version 300 es\nprecision highp float;\n"
                      "layout(location=0) in vec4 pos;\n"
                      "layout(location=1) in vec4 a1;\nlayout(location=2) in vec4 a2;\n"
                      "layout(location=3) in vec4 a3;\nlayout(location=4) in vec4 a4;\n"
                      "layout(location=5) in vec4 a5;\nlayout(location=6) in vec4 a6;\n"
                      "layout(location=7) in vec4 a7;\n"
                      "uniform vec4 tint[2];\nuniform int which;\nout vec4 c;\n"
                      "void main() { gl_Position = pos;\n"
                      "c = (a1 + a2 + a3 + a4 + a5 + a6 + a7) * tint[which]; }\n",
                      "#version 300 es\nprecision highp float;\nin vec4 c;\nout vec4 o;\n"
                      "void main() { o = vec4(c.rgb, 1.0); }\n");
   glUniform4fv(glGetUniformLocation(p, "tint"), 2, tint);
   glUniform1i(glGetUniformLocation(p, "which"), 1);
   glGenBuffers(8, buf);
   for (int i = 0; i < 8; i++) {
      glBindBuffer(GL_ARRAY_BUFFER, buf[i]);
      glBufferData(GL_ARRAY_BUFFER, sizeof(tri), i ? part : tri, GL_STATIC_DRAW);
      glEnableVertexAttribArray(i);
      glVertexAttribPointer(i, 4, GL_FLOAT, GL_FALSE, 0, 0);
   }
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   check("8 vertex buffers", 0, 255, 0);
   for (int i = 1; i < 8; i++)
      glDisableVertexAttribArray(i);
   glDeleteBuffers(8, buf);
}

/* Uploads a 4x4 block into the middle of a 64x64 texture out of a buffer, as
 * Firefox does for every texture: one long-lived mapping, flushed in pieces.
 * The last texel of the block is green, everything else red. */
static void buffer_uploads(void)
{
   static const struct {
      const char *name;
      GLenum internal, format, type;
      int texel;
      unsigned char red[16], green[16];
   } fmt[] = {
      {"rgba8", GL_RGBA8, GL_RGBA, GL_UNSIGNED_BYTE, 4, {255, 0, 0, 255}, {0, 255, 0, 255}},
      {"bgra8", GL_BGRA8_EXT, GL_BGRA_EXT, GL_UNSIGNED_BYTE, 4, {0, 0, 255, 255}, {0, 255, 0, 255}},
      {"rgba32f", GL_RGBA32F, GL_RGBA, GL_FLOAT, 16, {0, 0, 0x80, 0x3f}, {0, 0, 0, 0, 0, 0, 0x80, 0x3f}},
      {"rgba32i", GL_RGBA32I, GL_RGBA_INTEGER, GL_INT, 16, {1}, {0, 0, 0, 0, 1}},
   };
   static const char *modes[] = {"buffer", "buffer, row length", "persistent mapping"};
   PFNGLBUFFERSTORAGEEXTPROC buffer_storage = (void *)eglGetProcAddress("glBufferStorageEXT");
   enum { OFFSET = 4096, ROW = 8 };

   for (unsigned f = 0; f < sizeof(fmt) / sizeof(fmt[0]); f++) {
      for (int mode = 0; mode < 3; mode++) {
         char name[64], fs[512];
         unsigned char *map;
         GLuint tex, buf, vbo;
         int row = mode ? ROW : 4, is_int = fmt[f].type == GL_INT;
         GLsizeiptr bytes = (GLsizeiptr)row * 4 * fmt[f].texel, size = OFFSET + bytes;
         snprintf(name, sizeof(name), "upload %s, %s", fmt[f].name, modes[mode]);
         /* Not a NULL check: libglvnd returns a stub for any name. */
         if (mode == 2 && !strstr((const char *)glGetString(GL_EXTENSIONS), "GL_EXT_buffer_storage")) {
            printf("SKIP %s: no GL_EXT_buffer_storage\n", name);
            continue;
         }
         glActiveTexture(GL_TEXTURE0);
         glGenTextures(1, &tex);
         glBindTexture(GL_TEXTURE_2D, tex);
         glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
         glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
         glTexStorage2D(GL_TEXTURE_2D, 1, fmt[f].internal, 64, 64);
         glGenBuffers(1, &buf);
         glBindBuffer(GL_PIXEL_UNPACK_BUFFER, buf);
         if (mode == 2) {
            buffer_storage(GL_PIXEL_UNPACK_BUFFER, size, NULL, GL_MAP_WRITE_BIT | GL_MAP_PERSISTENT_BIT_EXT);
            map = glMapBufferRange(GL_PIXEL_UNPACK_BUFFER, 0, size,
                                   GL_MAP_WRITE_BIT | GL_MAP_PERSISTENT_BIT_EXT | GL_MAP_FLUSH_EXPLICIT_BIT);
         } else {
            glBufferData(GL_PIXEL_UNPACK_BUFFER, size, NULL, GL_STREAM_DRAW);
            map = glMapBufferRange(GL_PIXEL_UNPACK_BUFFER, 0, size, GL_MAP_WRITE_BIT);
         }
         for (int i = 0; i < row * 4; i++)
            for (int b = 0; b < fmt[f].texel; b++)
               map[OFFSET + i * fmt[f].texel + b] = i == 3 * row + 3 ? fmt[f].green[b] : fmt[f].red[b];
         if (mode == 2)
            glFlushMappedBufferRange(GL_PIXEL_UNPACK_BUFFER, OFFSET, bytes);
         else
            glUnmapBuffer(GL_PIXEL_UNPACK_BUFFER);
         glPixelStorei(GL_UNPACK_ROW_LENGTH, row);
         glTexSubImage2D(GL_TEXTURE_2D, 0, 20, 30, 4, 4, fmt[f].format, fmt[f].type, (void *)OFFSET);
         glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);

         snprintf(fs, sizeof(fs),
                  "#version 300 es\nprecision highp float;\nuniform highp %ssampler2D t;\nout vec4 o;\n"
                  "void main() { o = vec4(vec3(texelFetch(t, ivec2(23, 33), 0).rgb), 1.0); }\n", is_int ? "i" : "");
         GLuint p = program("#version 300 es\nin vec4 pos;\nvoid main() { gl_Position = pos; }\n", fs);
         glUniform1i(glGetUniformLocation(p, "t"), 0);
         glGenBuffers(1, &vbo);
         glBindBuffer(GL_ARRAY_BUFFER, vbo);
         glBufferData(GL_ARRAY_BUFFER, sizeof(tri), tri, GL_STATIC_DRAW);
         glEnableVertexAttribArray(0);
         glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, 0);
         clear_red();
         glDrawArrays(GL_TRIANGLES, 0, 3);
         check(name, 0, 255, 0);
         if (mode == 2)
            glUnmapBuffer(GL_PIXEL_UNPACK_BUFFER);
         glBindBuffer(GL_PIXEL_UNPACK_BUFFER, 0);
         glDeleteBuffers(1, &buf);
         glDeleteBuffers(1, &vbo);
         glDeleteTextures(1, &tex);
      }
   }
}

/* Only the fan's second triangle covers the pixel that check reads. The first
 * vertex is a decoy, so the fan starts at an offset. */
static void fans(void)
{
   static const GLfloat v[] = {
      9, 9, 0.5f, 1, -1, -1, 0.5f, 1, 1, -1, 0.5f, 1, 1, -0.5f, 0.5f, 1, -1, 1, 0.5f, 1,
   };
   static const GLushort idx[] = {1, 2, 3, 4};
   GLuint vbo;
   program(vs_const, fs_green);
   glGenBuffers(1, &vbo);
   glBindBuffer(GL_ARRAY_BUFFER, vbo);
   glBufferData(GL_ARRAY_BUFFER, sizeof(v), v, GL_STATIC_DRAW);
   glEnableVertexAttribArray(0);
   glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, 0);
   glEnable(GL_CULL_FACE);
   clear_red();
   glDrawArrays(GL_TRIANGLE_FAN, 1, 4);
   check("fan, culled", 0, 255, 0);
   clear_red();
   glDrawElements(GL_TRIANGLE_FAN, 4, GL_UNSIGNED_SHORT, idx);
   check("indexed fan, culled", 0, 255, 0);
   glDisable(GL_CULL_FACE);
   glDeleteBuffers(1, &vbo);
}

/* Horizontal lines through the pixel that check reads. */
static void lines(void)
{
   static const GLfloat y = 1.0f / W;
   const GLfloat v[] = {-1, y, 0.5f, 1, 1, y, 0.5f, 1};
   GLuint vbo;
   program(vs_const, fs_green);
   glGenBuffers(1, &vbo);
   glBindBuffer(GL_ARRAY_BUFFER, vbo);
   glBufferData(GL_ARRAY_BUFFER, sizeof(v), v, GL_STATIC_DRAW);
   glEnableVertexAttribArray(0);
   glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, 0);
   clear_red();
   glDrawArrays(GL_LINES, 0, 2);
   check("lines", 0, 255, 0);
   clear_red();
   glDrawArrays(GL_LINE_STRIP, 0, 2);
   check("line strip", 0, 255, 0);
   glDeleteBuffers(1, &vbo);
}

/* What Firefox's WebRender leans on. */
/* Two uniform buffers, a small one first, as kitty has. zink declares them as
 * one array, and each read is checked against the size of its own buffer: the
 * element read from the second lies past the end of the first. */
static void uniform_buffers(void)
{
   static const char *vs =
      "#version 300 es\nlayout(location=0) in vec4 pos;\nuniform int at;\n"
      "layout(std140) uniform Small { vec4 s[2]; };\nlayout(std140) uniform Big { vec4 b[64]; };\n"
      "out vec4 c;\nvoid main() { c = s[at - 39] + b[at]; gl_Position = pos; }\n";
   static const char *fs =
      "#version 300 es\nprecision highp float;\nin vec4 c;\nout vec4 o;\nvoid main() { o = c; }\n";
   GLfloat small[2][4] = {{0}}, big[64][4] = {{0}};
   GLuint p = program(vs, fs), ubo[2];

   small[1][3] = 1;
   big[40][1] = 1;
   glGenBuffers(2, ubo);
   glBindBufferBase(GL_UNIFORM_BUFFER, 0, ubo[0]);
   glBufferData(GL_UNIFORM_BUFFER, sizeof(small), small, GL_STATIC_DRAW);
   glBindBufferBase(GL_UNIFORM_BUFFER, 1, ubo[1]);
   glBufferData(GL_UNIFORM_BUFFER, sizeof(big), big, GL_STATIC_DRAW);
   glUniformBlockBinding(p, glGetUniformBlockIndex(p, "Small"), 0);
   glUniformBlockBinding(p, glGetUniformBlockIndex(p, "Big"), 1);
   glUniform1i(glGetUniformLocation(p, "at"), 40);

   glBindBuffer(GL_ARRAY_BUFFER, 0);
   glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, tri);
   glEnableVertexAttribArray(0);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   check("two uniform buffers", 0, 255, 0);
   glDeleteBuffers(2, ubo);
   glDeleteProgram(p);
}

/* One program, its colour stored in another way for each draw. The layout is
 * compiled into the host's shader, so each one needs a shader of its own.
 * A flat varying takes the host's mesh path, which fetches the attributes
 * itself: Skia colours its rrects so. */
static void vertex_layouts(const char *interp, int reload)
{
   char vs[256], fs[256], name[96];
   snprintf(vs, sizeof(vs),
            "#version 300 es\nlayout(location=0) in vec4 pos;\nlayout(location=1) in vec4 attr;\n"
            "%s out vec4 c;\nvoid main() { c = attr; gl_Position = pos; }\n// %d\n", interp, reload);
   snprintf(fs, sizeof(fs),
            "#version 300 es\nprecision highp float;\n%s in vec4 c;\nout vec4 o;\nvoid main() { o = c; }\n",
            interp);
   static const GLubyte u8[3][4] = {{0, 255, 0, 255}, {0, 255, 0, 255}, {0, 255, 0, 255}};
   static const GLfloat f32[3][4] = {{0, 1, 0, 1}, {0, 1, 0, 1}, {0, 1, 0, 1}};
   /* Blue before each green: what a wrong offset or stride reads. */
   static const GLubyte pairs[6][4] = {{0, 0, 255, 255}, {0, 255, 0, 255}, {0, 0, 255, 255},
                                       {0, 255, 0, 255}, {0, 0, 255, 255}, {0, 255, 0, 255}};
   GLuint p = program(vs, fs);
   /* Chromium keeps program binaries on disk and loads them at start. */
   if (reload) {
      static char bin[1 << 20];
      GLsizei len = 0;
      GLenum format = 0;
      glGetProgramBinary(p, sizeof(bin), &len, &format, bin);
      glDeleteProgram(p);
      p = glCreateProgram();
      glProgramBinary(p, format, bin, len);
      GLint ok = 0;
      glGetProgramiv(p, GL_LINK_STATUS, &ok);
      printf("program binary: %d bytes, format 0x%x, link %d\n", len, format, ok);
      glUseProgram(p);
      interp = interp[0] == 'f' ? "flat reloaded" : "smooth reloaded";
   }

   glBindBuffer(GL_ARRAY_BUFFER, 0);
   glEnableVertexAttribArray(0);
   glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, tri);
   glEnableVertexAttribArray(1);

   glVertexAttribPointer(1, 4, GL_UNSIGNED_BYTE, GL_TRUE, 4, u8);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   snprintf(name, sizeof(name), "one %s program, ubyte4 norm", interp);
   check(name, 0, 255, 0);

   glVertexAttribPointer(1, 4, GL_FLOAT, GL_FALSE, 16, f32);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   snprintf(name, sizeof(name), "one %s program, then float4", interp);
   check(name, 0, 255, 0);

   glVertexAttribPointer(1, 4, GL_UNSIGNED_BYTE, GL_TRUE, 8, pairs[1]);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   snprintf(name, sizeof(name), "one %s program, then another stride", interp);
   check(name, 0, 255, 0);

   glDisableVertexAttribArray(1);
   glDeleteProgram(p);
}

/* zink sets the topology at draw time, so one host pipeline can serve strips
 * and lists alike. The first draw picks the topology the host compiles for.
 * The second is six vertices: an empty triangle, then one over the pixel
 * checked, which the list draws as its second triangle and the strip as its
 * fourth. */
static void topology_change(const char *name, GLenum first, GLenum second)
{
   static const GLfloat verts[] = {
      0.9f, 0.9f, 0, 1, 0.9f, 0.9f, 0, 1, 0.9f, 0.9f, 0, 1,
      -3, -1, 0.5f, 1,  3, -1, 0.5f, 1,   0, 3, 0.5f, 1,
   };
   char vs[256];
   /* A source of its own, so the host pipeline is new. */
   snprintf(vs, sizeof(vs), "// %s\nattribute vec4 pos;\nvoid main() { gl_Position = pos; }\n", name);
   GLuint p = program(vs, fs_green);

   glBindBuffer(GL_ARRAY_BUFFER, 0);
   glEnableVertexAttribArray(0);
   glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, verts);
   clear_red();
   glDrawArrays(first, 3, 3);
   check(name, 0, 255, 0);
   clear_red();
   glDrawArrays(second, 0, 6);
   char then[64];
   snprintf(then, sizeof(then), "%s, then the other", name);
   check(then, 0, 255, 0);
   glDeleteProgram(p);
}

static void webrender(void)
{
   static const GLfloat ftexels[] = {1, 0, 0, 1, 0, 1, 0, 1};
   static const GLint itexels[] = {1, 0, 0, 1, 0, 1, 0, 1};
   GLuint tex[2];
   glGenTextures(2, tex);
   for (int i = 0; i < 2; i++) {
      glActiveTexture(GL_TEXTURE0 + i);
      glBindTexture(GL_TEXTURE_2D, tex[i]);
      glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
      glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
      if (i == 0)
         glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA32F, 2, 1, 0, GL_RGBA, GL_FLOAT, ftexels);
      else
         glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA32I, 2, 1, 0, GL_RGBA_INTEGER, GL_INT, itexels);
   }

   static const char pass[] = "o = c;";
   webrender_step("ivec4 per instance", "c = d;", "smooth", pass, 0);
   webrender_step("ivec4 per instance, indexed", "c = d;", "smooth", pass, 1);
   webrender_step("ivec4 per instance, flat", "c = d;", "flat", pass, 1);
   webrender_step("gl_InstanceID", "c = d * float(gl_InstanceID);", "smooth", pass, 1);
   webrender_step("gl_VertexID", "c = gl_VertexID < 3 ? d : vec4(1);", "smooth", pass, 1);
   webrender_step("uniform array in vs", "c = tint[data.y];", "smooth", pass, 1);
   webrender_step("texelFetch float in vs", "c = texelFetch(ftex, ivec2(data.y, 0), 0);", "smooth", pass, 1);
   webrender_step("texelFetch int in vs", "c = vec4(texelFetch(itex, ivec2(data.y, 0), 0));", "smooth", pass, 1);
   webrender_step("texelFetch in fs", "c = d;", "flat", "o = texelFetch(ftex, ivec2(int(c.y), 0), 0);", 1);

   /* Firefox starts every instanced draw at an offset into one buffer. */
   base_instance = 1;
   webrender_step("base instance", "c = d;", "flat", pass, 1);
   webrender_step("base instance, gl_InstanceID", "c = d * float(1 - gl_InstanceID);", "flat", pass, 1);
   base_instance = 0;

   glEnable(GL_BLEND);
   glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
   webrender_step("premultiplied blend", "c = d;", "smooth", pass, 1);
   glDisable(GL_BLEND);
   glDeleteTextures(2, tex);
}

int main(void)
{
   EGLDisplay dpy = eglGetPlatformDisplay(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
   if (!eglInitialize(dpy, NULL, NULL)) {
      printf("eglInitialize failed 0x%x\n", eglGetError());
      return 1;
   }
   eglBindAPI(EGL_OPENGL_ES_API);
   const EGLint cattr[] = {EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_NONE};
   EGLConfig cfg;
   EGLint n = 0;
   eglChooseConfig(dpy, cattr, &cfg, 1, &n);
   /* ES3 for GL_RGB10_A2 renderbuffers; every other step is ES2. */
   const EGLint xattr[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
   EGLContext ctx = eglCreateContext(dpy, n ? cfg : NULL, EGL_NO_CONTEXT, xattr);
   if (!ctx || !eglMakeCurrent(dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, ctx)) {
      printf("context failed 0x%x\n", eglGetError());
      return 1;
   }
   printf("renderer: %s\n", glGetString(GL_RENDERER));

   GLuint fbo, color, depth;
   glGenFramebuffers(1, &fbo);
   glBindFramebuffer(GL_FRAMEBUFFER, fbo);
   glGenRenderbuffers(1, &color);
   glBindRenderbuffer(GL_RENDERBUFFER, color);
   glRenderbufferStorage(GL_RENDERBUFFER, GL_RGBA8_OES, W, W);
   glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, color);
   glGenRenderbuffers(1, &depth);
   glBindRenderbuffer(GL_RENDERBUFFER, depth);
   glRenderbufferStorage(GL_RENDERBUFFER, GL_DEPTH_COMPONENT16, W, W);
   glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_DEPTH_ATTACHMENT, GL_RENDERBUFFER, depth);
   printf("fbo status 0x%x\n", glCheckFramebufferStatus(GL_FRAMEBUFFER));
   glViewport(0, 0, W, W);

   clear_red();
   check("clear", 255, 0, 0);

   GLuint vbo;
   glGenBuffers(1, &vbo);
   glBindBuffer(GL_ARRAY_BUFFER, vbo);
   glBufferData(GL_ARRAY_BUFFER, sizeof(tri), tri, GL_STATIC_DRAW);
   glEnableVertexAttribArray(0);
   glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, 0);

   program(vs_const, fs_green);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   check("vbo tri, const color", 0, 255, 0);

   GLuint p = program(vs_const, fs_uniform);
   glUniform4f(glGetUniformLocation(p, "color"), 0, 0, 1, 1);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   check("fs uniform color", 0, 0, 255);

   p = program(vs_mvp, fs_green);
   const GLfloat ident[16] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
   glUniformMatrix4fv(glGetUniformLocation(p, "mvp"), 1, GL_FALSE, ident);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   check("vs uniform mvp", 0, 255, 0);

   glEnable(GL_DEPTH_TEST);
   glDepthFunc(GL_LESS);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   check("depth test LESS, z=0.5", 0, 255, 0);

   glEnable(GL_CULL_FACE);
   glCullFace(GL_BACK);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   check("+cull back (ccw front)", 0, 255, 0);
   glDisable(GL_CULL_FACE);
   glDisable(GL_DEPTH_TEST);

   glBindBuffer(GL_ARRAY_BUFFER, 0);
   glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, 0, tri);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   check("client-memory vertices", 0, 255, 0);

   GLushort idx[] = {0, 1, 2};
   clear_red();
   glDrawElements(GL_TRIANGLES, 3, GL_UNSIGNED_SHORT, idx);
   check("indexed draw", 0, 255, 0);

   /* es2gears' layout: one VBO, position and normal interleaved, stride 24. */
   static const GLfloat inter[] = {
      -3.0f, -1.0f, 0.5f, 0.0f, 0.0f, 1.0f,
       3.0f, -1.0f, 0.5f, 0.0f, 0.0f, 1.0f,
       0.0f,  3.0f, 0.5f, 0.0f, 0.0f, 1.0f,
   };
   GLuint ivbo;
   glGenBuffers(1, &ivbo);
   glBindBuffer(GL_ARRAY_BUFFER, ivbo);
   glBufferData(GL_ARRAY_BUFFER, sizeof(inter), inter, GL_STATIC_DRAW);
   const char *vs_inter =
      "attribute vec3 pos;\n"
      "attribute vec3 normal;\n"
      "varying vec3 c;\n"
      "void main() { c = normal; gl_Position = vec4(pos, 1.0); }\n";
   const char *fs_varying =
      "precision mediump float;\n"
      "varying vec3 c;\n"
      "void main() { gl_FragColor = vec4(c, 1.0); }\n";
   p = program(vs_inter, fs_varying);
   GLint nloc = glGetAttribLocation(p, "normal");
   glVertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, 24, (void *)0);
   glEnableVertexAttribArray(nloc);
   glVertexAttribPointer(nloc, 3, GL_FLOAT, GL_FALSE, 24, (void *)12);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 0, 3);
   check("interleaved pos+normal s24", 0, 0, 255);

   /* es2gears draws strips with a non-zero first vertex. Three dummy
    * vertices, then the triangle the earlier steps drew. */
   static const GLfloat strip[] = {
       9.0f,  9.0f, 0.5f, 1.0f, 0.0f, 0.0f,
       9.0f,  9.0f, 0.5f, 1.0f, 0.0f, 0.0f,
       9.0f,  9.0f, 0.5f, 1.0f, 0.0f, 0.0f,
      -3.0f, -1.0f, 0.5f, 0.0f, 0.0f, 1.0f,
       3.0f, -1.0f, 0.5f, 0.0f, 0.0f, 1.0f,
       0.0f,  3.0f, 0.5f, 0.0f, 0.0f, 1.0f,
   };
   glBufferData(GL_ARRAY_BUFFER, sizeof(strip), strip, GL_STATIC_DRAW);
   clear_red();
   glDrawArrays(GL_TRIANGLE_STRIP, 3, 3);
   check("strip, first=3", 0, 0, 255);
   clear_red();
   glDrawArrays(GL_TRIANGLES, 3, 3);
   check("triangles, first=3", 0, 0, 255);

   /* zink picks an A2R10G10B10 swapchain for es2gears' 10-bit config.
    * Render into that format offscreen: a pass leaves only presentation. */
   GLuint c10;
   glGenRenderbuffers(1, &c10);
   glBindRenderbuffer(GL_RENDERBUFFER, c10);
   glRenderbufferStorage(GL_RENDERBUFFER, 0x8059 /* GL_RGB10_A2 */, W, W);
   glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, c10);
   printf("rgb10a2 fbo status 0x%x glError 0x%x\n", glCheckFramebufferStatus(GL_FRAMEBUFFER), glGetError());
   clear_red();
   check("rgb10a2 clear", 255, 0, 0);
   glDrawArrays(GL_TRIANGLES, 3, 3);
   check("rgb10a2 draw", 0, 0, 255);

   /* Last: they leave their own program and attributes bound. */
   vertex_formats();
   webrender();
   blits();
   many_vertex_buffers();
   fans();
   buffer_uploads();
   lines();
   uniform_buffers();
   vertex_layouts("smooth", 0);
   vertex_layouts("flat", 0);
   vertex_layouts("smooth", 1);
   vertex_layouts("flat", 1);
   topology_change("strip first", GL_TRIANGLE_STRIP, GL_TRIANGLES);
   topology_change("list first", GL_TRIANGLES, GL_TRIANGLE_STRIP);

   return 0;
}
