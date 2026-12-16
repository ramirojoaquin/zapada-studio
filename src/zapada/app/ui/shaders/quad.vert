#version 440
// One quad per instance (a strip of 4 vertices): rounded rectangles, gradients and textures.
layout(location = 0) in vec4 rect;
layout(location = 1) in vec4 uvRect;
layout(location = 2) in vec4 color0;
layout(location = 3) in vec4 color1;
layout(location = 4) in vec4 color2;
layout(location = 5) in vec4 shape;
layout(location = 6) in float mode;

layout(location = 0) out vec2 vPosition;
layout(location = 1) out vec2 vUv;
layout(location = 2) flat out vec4 vRect;
layout(location = 3) flat out vec4 vColor0;
layout(location = 4) flat out vec4 vColor1;
layout(location = 5) flat out vec4 vColor2;
layout(location = 6) flat out vec4 vShape;
layout(location = 7) flat out float vMode;

layout(std140, binding = 0) uniform Frame {
    // logical width and height, physical pixels per logical pixel, sign of the NDC y axis
    vec4 viewport;
};

void main()
{
    vec2 corner = vec2(float(gl_VertexIndex & 1), float(gl_VertexIndex >> 1));
    // Shapes with a smoothed edge grow by one physical pixel so the antialiasing fits.
    float grow = (mode < 3.5 || mode > 5.5) ? 1.0 / viewport.z : 0.0;
    vec2 position = rect.xy - grow + corner * (rect.zw + 2.0 * grow);
    vec2 span = max(rect.zw, vec2(1e-6));
    vUv = uvRect.xy + (position - rect.xy) / span * (uvRect.zw - uvRect.xy);
    vPosition = position;
    vRect = rect;
    vColor0 = color0;
    vColor1 = color1;
    vColor2 = color2;
    vShape = shape;
    vMode = mode;
    vec2 ndc = position / viewport.xy * 2.0 - 1.0;
    gl_Position = vec4(ndc.x, -ndc.y * viewport.w, 0.0, 1.0);
}
