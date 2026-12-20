# Venus zink investigation state

Guest: NixOS aarch64-linux under QEMU on Apple Silicon. Guest Mesa Venus ->
virtio-gpu -> host virglrenderer (UTM fork) -> MoltenVK (UTM fork) -> Metal.
Runner: `hosts/macbook/venus-vm/default.nix`.
Test: `nix build --file hosts/macbook/venus-vm run --no-link --print-out-paths`,
then `VENUS_OUT=<dir> TMPDIR=<dir> <run>/bin/venus-vm`. Writes desktop-test.txt,
vkcube-N.png, es2gears-*.png, vulkaninfo-full.txt, dumpNN.spv, journal.txt.

Prior art: transcript `ca54106b` (claude, ~Oct 10-11). Fixed vkcube
resize deadlock via mesa-wsi-wl-retired-fifo-wait.patch (5/5 vkcube at ~9.1s,
holds across all runs below). Pushed as develop 33c8d34d.

## Commits on develop (all pushed)

- 90c79a3e: two crash guards + zink-run tracing (VN_DEBUG=result,
  ZINK_DEBUG=spirv, dumpNN.spv copied to /out).
- aa75215c: GS/SPIR-V fixes + host validation (VKR_DEBUG=validate,
  VK_LAYER_PATH wired in run wrapper). Test scaffolding kept on purpose:
  zero output when healthy.
- 25fffc9c: this file.
- 5901a6b7: mesh-wrapper + static-vertex-input patches. Adds MVK_CONFIG_SHADER_DUMP_DIR to the
  run wrapper (full .metal per shader lands in $VENUS_OUT/mvkdump).

Local (NOT in repo, regenerable): UTM SPIRV-Cross 939b40b built in
/tmp/scx-build (static libs) + /tmp/scx-build/driver.cpp replicating
MoltenVK's conversion config (discrete set 0, robust2, mesh, UBO->buffer 1,
sizes->buffer 26). Reproduces host output byte-similar, including the bugs.
`xcrun metal -c` validates candidates (needed one
`xcodebuild -downloadComponent MetalToolchain`).
Reference clone: ~/Dynamist/SPIRV-Cross @ 939b40b (geometry-shaders tip;
nothing newer upstream).

Patches in hosts/macbook/venus-vm/ (all against Mesa 26.2.2 / UTM pins):

- mesa-zink-discard-null.patch: kopper invalidates depth/stencil through
  glthread on every swap; on Venus the attachment has a renderbuffer with
  Complete=true but texture==NULL -> SEGV in discard_attachments. Guard +
  log. Log FIRES every zink run: depth resource genuinely missing.
- mesa-venus-getpipelinecachedata-null-ring.patch: zink disk-cache thread
  ("zcq") calls vkGetPipelineCacheData with no TLS ring; vn_get_target_ring
  returns NULL and vn_GetPipelineCacheData passed it to submit (its three
  pipeline-create siblings check). Same check added. Behavior verified:
  SEGV -> ordered path.
- mesa-venus-sync-pipeline-create.patch: force sync graphics-pipeline
  creates. Async create on another ring reached the host after the bind;
  host failed lookup (object 131, type 19 = Pipeline) -> CS wedge -> guest
  ring abort. Now the guest reports the real error instead.
- mesa-zink-pv-primitive-id-dedup.patch: provoking-vertex lowering loaded
  PrimitiveId as sysval although the generated passthrough GS already
  carried it as a varying -> two BuiltIn-PrimitiveId inputs (VUID-09658).
  Reuse the varying. Dumped GS validates clean with current spirv-val.
- spirv-cross-robust-size-index.patch (UTM SPIRV-Cross 939b40b):
  robustness2 path declares pointer-typed per-descriptor size name for an
  arrayed descriptor but get_robust_buffer_array_length used it as scalar.
  zink wraps a lone UBO in struct[1]. Fix indexes [0] for literal
  single-element arrays. Proven locally: unpatched UTM binary emits bare
  `BufferSize / 4u`, patched emits `[0]`.
- spirv-cross-mesh-wrapper.patch (same pin, 8 hunks, all in
  emit_mesh_wrapper + discrete call sites): the wrapper called the inner
  function with the descriptor ARRAY name while it declares per-element
  `<name>_i` parameters (both object and mesh wrappers) -> undeclared
  identifier; the mesh wrapper copied the per-PRIMITIVE PrimitiveId input
  as if per-vertex (garbage `VARYING_SLOT_PRIMITIVE_ID` lines) and never
  passed gl_PrimitiveID; vertex-index scaling was inverted (strip x3,
  list x1). Fix: forward each element, skip PrimitiveId in the copy loop,
  carry the primitive ID in a new Payload member `spvPrimitiveID`
  (object threadgroup index; MoltenVK MVKCmdDraw dispatches one
  single-thread object group per primitive, threadCount = primitive
  count, so positionInGrid.x IS the primitive index), pass
  `payload.spvPrimitiveID`, scale non-strip triangles x3 / lines x2.
  Verified: VS+GS+FS all compile under `xcrun metal` (0 errors), host
  run shows 0 compile errors and the same wiring in the dumped .metal.
- mesa-zink-venus-static-vertex-input.patch (3 hunks): UTM-mesh bakes
  PIPELINE vertex state at compile time, so dynamic state never reaches
  the object shader. Force fully static on Venus via
  zink_driver_is_venus: have_EXT_vertex_input_dynamic_state=false
  (zink_screen.c), uses_dynamic_stride=false (zink_context.c),
  skip the check_vertex_strides recompute (zink_program_state.hpp).
  Verified: dump shows `vertexIndex * 24` (was `* 0`).
- moltenvk-tmp-vertex-log.patch (TEMPORARY, host MoltenVK fprintf of
  vaCnt/vbCnt/bindings/strides; REMOVE before finishing): proved zink
  sends stride=0 in the pipeline (dynamic-state dummies), which is
  expected and correct on real drivers.

## Causal chain, current end

1. Mesa defaults ProvokingVertex=LAST (_mesa_init_lighting). Venus lacks
   EXT_provoking_vertex (Metal limitation), so zink lowers EVERY draw
   through a generated passthrough GS (lower_pv_mode).
2. That GS compiled to invalid SPIR-V (dedup patch) -> rejected. FIXED.
3. Its UBO access compiled to invalid MSL (robust-size patch) -> Metal
   rejects with pointer-vs-scalar. FIXED.
4. The mesh WRAPPER (UTM geometry-shaders branch, brand-new code) passed
   array names for element params, dropped gl_PrimitiveID, scaled
   vertices backwards. FIXED (mesh-wrapper patch); all three shaders
   compile under Apple's Metal (0 errors) and on the host (0 errors).
5. Vertex fetches used stride 0: zink uses vertex_input_dynamic_state +
   dynamic binding stride (both legal; real drivers consume them at draw
   time), but UTM-mesh bakes pipeline state at compile time. Recorded as
   static-vertex-input patch (3 flags). FIXED: dump shows stride 24.
6. CURRENT: gears runs 600 frames @ ~120 FPS, pipelines compile, draws
   execute, host validation silent -- but the window is BLACK. virgl
   gears renders fine (same run), so it is zink-pipeline-side, not
   environment. Depth texture still NULL (guard log still fires).
   Prime suspect ranking: (a) depth test with no depth buffer discards
   everything; (b) FS UBO content wrong (FS reads uniforms via buffer(1);
   zeros -> black); (c) mesh rasterizer state (viewport/scissor/cull).
   Ruled OUT by dump inspection: FS<->mesh location linkage matches
   (locn0 both sides), vertex fetch code now correct.

7. Black window = no depth buffer. Probes (since removed) showed every
   window depth create failing in every format: zink got
   memoryTypeBits 0x0 from vkGetImageMemoryRequirements. Cause in
   MoltenVK (UTM pin AND upstream main): MVKPixelFormats offers
   HOST_IMAGE_TRANSFER on depth formats, so zink adds
   VK_IMAGE_USAGE_HOST_TRANSFER (usage 0x400027); MVKImage then limits
   a depth attachment to private types and host transfer removes
   private types -> 0. Fix: moltenvk-depth-no-host-transfer.patch drops
   the feature for depth/stencil formats. Upstream report candidate.
8. Still black after 7. Split by experiments (all env or test-only):
   - Headless gltest.c (surfaceless EGL, FBO, glReadPixels): zink PASSES
     clear, VBO, VS/FS uniforms, depth, cull, client arrays, indexed,
     interleaved stride 24, strips with first>0. Same as virgl.
   - Keeping draws off the generated PV GS (no mesh path): still black.
     Mesh path is not the cause.
   - es2gears with a red clear: virgl window red, zink window BLACK.
     Not even the clear arrives: frames never reach the screen.
   - API dump: vkcube swapchain R16G16B16A16_SFLOAT/FIFO (works); zink
     A2R10G10B10_UNORM_PACK32/MAILBOX/PASS_THROUGH. EGL ranks the
     10-bit config first.
   - allow_rgb10_configs=false: zink gears RENDER CORRECTLY in the
     window. MESA_VK_WSI_PRESENT_MODE=fifo alone: still black.
   - gltest into a GL_RGB10_A2 renderbuffer under zink: PASS. Rendering
     is fine; the import is not.
9. Cause: niri (virgl) imports the 10-bit BGR Venus blob; UTM vrend
   wraps it as MTLPixelFormatBGR10A2Unorm. ANGLE validates that as an
   EGLImage but maps it to GL_BGR10_A2_ANGLEX, NeverSupported for
   texturing (angle formatutils.cpp:1148, pin 7ab02e1d). niri samples an
   incomplete texture: opaque black, no error anywhere.
   Fix: virglrenderer-metal-bgr10a2-import.patch wraps it as
   RGB10A2Unorm and swaps R/B in vrend sampler views (metal_swap_rb).
   Verified: zink gears render with correct colours on the default
   10-bit config. Upstream report candidate (UTM virglrenderer).
10. With the PV GS back on, gears drew as wedges; gltest failed every
   first>0 draw under zink only. UTM mesh path: MoltenVK dropped
   firstVertex/vertexOffset (logged "not supported yet"), uploaded
   DrawInfo before setting topoStrip, and the wrapper fetched odd strip
   triangles i,i+1,i+2 (Vulkan: i,i+2,i+1; culling drops them).
   Fix: moltenvk-mesh-base-vertex.patch + spirv-cross-mesh-base-vertex
   .patch (shared DrawInfo.baseVertex). Verified: gltest all PASS on
   zink and virgl, gears solid and correct, vkcube 5/5.
   Still unsupported on the mesh path: firstInstance, and indirect draws
   (MVKCmdDraw rejects both with a log line).

## Desktop guests (2026-12-20)

`macdesk` (attributes `niri`, `domicile` in `hosts/macbook/venus-vm`): a
compositor on the whole screen, or `macdesk --window`. ssh: 127.0.0.1:2226.
Mesa 26.3.2. domicile is a prebuilt store path copied from shitbox
(`domicile.nix`), run on zink.

11. domicile on virgl: Chromium's ANGLE refuses ES 3.0 ("Requested version is
    not supported") and the desk draws on the CPU. Its Vulkan backend
    (`--use-angle=vulkan`) refuses it too.
12. zink, GPU process aborts: host "failed to look up object N of type 8".
    Venus could not import shm (macOS's stand-in for dma_buf) into another
    context. Fix: virglrenderer-venus-import-shm.patch.
13. zink, coloured triangles: the mesh path read packed vertex formats as
    floats and instanced attributes per vertex. Fix:
    {moltenvk,spirv-cross}-mesh-vertex-formats.patch. MVKFormatType is the
    type a shader sees, not the stored one.
14. Firefox blank on zink, six causes, all on the mesh path. Fixes are the
    spirv-cross-* and moltenvk-mesh-* patches of the same name:
    - base-instance: every WebRender draw has a first instance.
    - reserve-sampler: Mesa's blit shader names a variable `sampler`.
    - draw-info-slot: fixed buffer slot 20 collided at eight vertex buffers.
    - fans: MoltenVK turns a fan into an indirect draw, which the path drops.
      Mesa's blits are fans.
    - mask-layer: the vertex half wrote gl_Layer into the payload, the geometry
      half's struct lacks it. Mesa uploads a texture from a buffer (PBO) that
      way, so every such upload was lost.
    - lines: the topology was never passed on.
    Now 68 of 68 in gltest; Firefox's recording matches llvmpipe in 304 of 306
    frames, and the other two are its first, where zink is ahead.
    Limit: a layer set by a vertex shader is dropped, so a buffer upload into
    an array or 3D texture lands in layer 0.
15. Full screen: qemu-cocoa-fullscreen.patch. QEMU changed the window's style
    during the transition. Ctrl+Option+F enters and leaves. macOS places a
    full-screen window below the camera notch (guest 3024x1898 on a 3024x1964
    panel) and refuses a frame over it. So in full screen the pointer stays in
    the window: it used to leave into the strip, where macOS's cursor showed.
16. Trackpad scrolling: qemu-fine-scroll.patch. QEMU has a `scroll` input event
    in 1/120 notch, also over QMP. It reaches the guest through virtio-tablet,
    not usb-tablet. One trackpad point moves a page in domicile by one pixel.
    Firefox moves about 1.9 vertically: it doubles a mouse wheel
    (mousewheel.system_scroll_override). virtio-tablet must not offer
    BTN_TOUCH: domicile then takes it for a touchscreen.
17. Kitty blank on zink: spirv-cross-robust-descriptor-index.patch. The bounds
    check on an array of uniform buffers used the array of their sizes as one
    size. gltest has a step for it; now 69 of 69.
18. The store is on virtiofs (2026-12-20), not 9p. QEMU supports vhost-user on
    macOS but needs `--enable-vhost-user`, and guest memory from
    memory-backend-shm. virtiofsd is christhomas' port, the source of upstream's
    draft merge request 329, plus virtiofsd-macos-dir-snapshot.patch: the port
    read a whole directory again for each piece of a listing. The patch is
    offered to the port: https://github.com/christhomas/virtiofsd/pull/12. Drop
    it here when a release holds it. macdesk.py starts it. Measured on the same desktop, caches dropped, 162,483 store entries:

    | | 9p | virtiofs |
    | --- | --- | --- |
    | desk lit after boot | 18.4 s | 9.2 s |
    | Firefox's first window | 145 s | 4.6 s |
    | read libxul.so, 249 MB | 5.4 s | 0.08 s |
    | `ls -f /nix/store` | 57 s | 0.17 s |
19. Blue boxes in domicile (2026-12-20): a box with a border and rounded
    corners came up as a blue box in about one desktop session in four. The
    cause was a stale program binary. Chromium keeps program binaries on disk
    and loads them at start, at a time that varies. Mesa accepts a binary when
    the guest Mesa build and the Vulkan pipelineCacheUUID match. MoltenVK
    hashes its source revision into that UUID, and our patches do not change
    the revision. So a binary that Chromium stored under an older host build
    still loaded. Now the revision is a hash of MoltenVK's output path, which
    changes with every patch and input. Measured:
    - Engine shader caches emptied before each session: 0 of 8 blue, against
      7 of 13 before.
    - A binary saved under the old host: link status 1 there, 0 under the new
      one.
    - New host: 0 blue in 6 sessions with page and menu open.
    Not found: which host change made the old binaries wrong. gltest's program
    binary round trip passes on the same build.

How to debug an app like Firefox here: record with
`apitrace trace --api=egl`, replay with `eglretrace --headless` on an Xwayland
started with MESA_LOADER_DRIVER_OVERRIDE=zink (on Xvfb zink falls back to
llvmpipe), compare with LIBGL_ALWAYS_SOFTWARE=1 on Xvfb. Host reasons:
MVK_CONFIG_LOG_LEVEL=3, and MVK_CONFIG_SHADER_DUMP_DIR for the MSL. A shader
the host rejects shows in the guest only as "vkCreateGraphicsPipelines failed".

Frame rate, es2gears on zink in domicile: 120 FPS for 25 s, then 97-100.

Open:

- A virgl client under a zink compositor kills the compositor. Host: "failed to
  import resource: invalid res_id N". Seen twice, both times as Firefox started
  with MESA_LOADER_DRIVER_OVERRIDE unset.
- virtiofsd on macOS holds a descriptor for each file the guest knows, and
  macOS allows 92,160 in a process. `ls -l /nix/store` in the guest then fails
  with "Too many open files" until the guest drops its caches. Linux hosts use
  file handles instead. macOS can open a file by number, as
  /.vol/<device>/<inode>: libkrun does.
- An app run over ssh needs MESA_LOADER_DRIVER_OVERRIDE=zink, or it is the
  virgl client above and ends the session.
- Killing the engine's GPU process leaves the desk black for good.
- Not tried by hand: Cmd+Tab and Cmd+Space capture, which needs Accessibility.
- Scrolling was tested with synthetic precise events, not with fingers. The
  guest sees a wheel, so it gets no finger-lift and no pinch.
- es2gears under niri fell from 120 to about 20 FPS within 15 s, on virgl and
  zink, at two window sizes. Not reproduced in domicile. Cause unknown.
- `domicile screenshot` writes a blank white image.
- Audio: PipeWire has the sink. Nobody has listened to it.

Traps: a gltest run counts only if it names the Apple GPU; with no host ICD
zink falls back to llvmpipe, which passes everything. MoltenVK's ICD file is in
the `out` output, and `nix build` links `bin`.

## Rejected hypotheses (do not retry)

- no_gpl (VN_DEBUG=result,no_gpl): identical failure, same object id.
- fb==NULL vs texture==NULL for the discard crash: the texture-NULL log
  fires; fb guard never fired.
- Upstream Mesa already fixed: searched, nothing found.
- "zink sends stride 0 = zink bug": NO. Temporary MoltenVK probe showed
  the PIPELINE carries stride 0 because zink uses EXT_vertex_input_dynamic
  _state + BINDING_STRIDE dynamic state (both advertised by Venus, both
  consumed at draw time on real drivers). The mesh compiler is the only
  consumer that reads pipeline state. Do not "fix" zink's strides; the
  static-vertex-input patch is the correct scope.
- have_EXT_vertex_input_dynamic_state=false ALONE fixes strides: NO.
  Second dynamic mechanism (uses_dynamic_stride, from EDS) keeps
  pipelines dynamic via check_vertex_strides recompute. All three flags
  are needed (screen + context + program_state.hpp).
- Object stage missing its UBO/size buffers (uniforms read 0 -> all
  positions at origin): NO. MTL_DEBUG_LAYER=1 MTL_SHADER_VALIDATION=1
  (env on the runner; set *_ERROR_MODE=nslog) gives zero API or GPU
  validation errors in virgl_render_server. The 12k "INF or NAN in
  interpolant _uvso_g0" reports come from qemu-system-aarch64 itself
  (ANGLE display path), not the guest's pipelines.
- Host "vkr:" validation spam (FOREIGN queue family, host-pointer import
  handleTypes, command pool queue family): present in vkcube runs that
  render fine. Not the black-window cause.
- Metal texture-descriptor swizzle for the 10-bit import: NO. Metal
  asserts (swizzle forbids ShaderWrite/RenderTarget usage, QEMU aborts);
  sample-only usage avoids that, but ANGLE samples through its own views
  and drops the swizzle (red and blue come out swapped).
- Forced FIFO present mode (zink uses MAILBOX): no effect on the black
  window.
- R3 (skip generated GS when no flat varyings): MOOT. The mesh path
  works; killing the GS is no longer needed or wanted.

## Device facts (guest vulkaninfo-full.txt)

- Virtio-GPU Venus (Apple M5 Pro), driver 26.2.2. Missing: logicOp,
  customBorderColor, depth_clip_enable (zink warns, continues).
- geometryShader=true BUT maxGeometry*=0 (UTM MoltenVK MVKDevice.mm sets
  zeros; mesh path needs private API, which is off). Consequence, now
  understood: UTM compiles EVERY GS pipeline as mesh (for_mesh_pipeline
  forced for ExecutionModelGeometry; VS as [[object]]). The mesh path is
  prototype-grade but functional after the patches above.
- uniformBufferStandardLayout=true, scalarBlockLayout=true.
- vertexInputDynamicState=true + EDS present: zink uses both dynamic
  mechanisms; static-vertex-input patch opts Venus out (see above).

## Symbolization recipe (aarch64-linux binaries on darwin)

Guest mesa ships a -debug output (copied from builder on rebuild).
`nix shell --file /etc/nixpkgs llvm --command llvm-symbolizer
--obj=<...-debug>/lib/debug/libgallium-26.2.2.so --functions=linkage
--inlining --demangle <offsets>`. Same for libvulkan_virtio.so. Used to
attribute: discard_attachments fbobject.c:5672 block; cache_put_job
zink_screen.c:388; vn_ring_submit_command vn_ring.c:708 (ring==NULL);
vn_get_target_ring NULL return.

## Next steps

R6: report steps 7, 9 and 10 upstream (MoltenVK, UTM virglrenderer,
UTM MoltenVK/SPIRV-Cross geometry-shaders branch).
R8: indirect draws and firstInstance on the mesh path (step 10). Any GL
app using glDrawArraysIndirect or base-instance draws hits it under zink.
R7: SPIRV-Cross emits a variable named `sampler` that Metal rejects
("must use 'struct' tag to refer to type 'sampler'"); seen with
GALLIUM_HUD=fps under zink, which then aborts.
R5: hand-written patch hygiene: always verify with `patch -p1 --dry-run`
against pristine sources; hand-counted hunk headers bit twice (missing
trailing context line; 9-vs-10-space indent). Generate via diff where
possible.
