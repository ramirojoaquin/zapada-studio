#version 440
// Modes: 0 a solid or gradient shape, 1 to 3 a mask (red, green or blue channel) tinted with the gradient,
// 4 a premultiplied image with opacity, 5 the same image read transposed (screen x walks the rows of the texture,
// screen y its columns), 6 an outline: the rectangle with corners of the radius in vShape.x (a circle when it is half the side), drawn as a
// stroke of the width in vShape.w that grows inward from its edge, with the color of vColor0, smoothed at the device's resolution.
layout(location = 0) in vec2 vPosition;
layout(location = 1) in vec2 vUv;
layout(location = 2) flat in vec4 vRect;
layout(location = 3) flat in vec4 vColor0;
layout(location = 4) flat in vec4 vColor1;
layout(location = 5) flat in vec4 vColor2;
layout(location = 6) flat in vec4 vShape;
layout(location = 7) flat in float vMode;

layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform Frame {
    vec4 viewport;
};
layout(binding = 1) uniform sampler2D source;

vec4 gradientColor()
{
    float t = clamp((vPosition.y - vShape.x) / max(vShape.y - vShape.x, 1e-6), 0.0, 1.0);
    float middle = vShape.z;
    if (t <= middle)
        return mix(vColor0, vColor1, middle > 0.0 ? t / middle : 1.0);
    return mix(vColor1, vColor2, (t - middle) / max(1.0 - middle, 1e-6));
}

void main()
{
    if (vMode < 0.5) {
        vec2 half_size = vRect.zw * 0.5;
        vec2 local = vPosition - (vRect.xy + half_size);
        float radius = min(vShape.w, min(half_size.x, half_size.y));
        vec2 q = abs(local) - half_size + radius;
        float edge = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - radius;
        float coverage = clamp(0.5 - edge * viewport.z, 0.0, 1.0);
        fragColor = gradientColor() * coverage;
    } else if (vMode < 3.5) {
        vec4 mask = texture(source, vUv);
        float coverage = vMode < 1.5 ? mask.r : (vMode < 2.5 ? mask.g : mask.b);
        fragColor = gradientColor() * coverage;
    } else if (vMode < 4.5) {
        fragColor = texture(source, vUv) * vColor0.a;
    } else if (vMode < 5.5) {
        fragColor = texture(source, vUv.yx) * vColor0.a;
    } else {
        vec2 half_size = vRect.zw * 0.5;
        float limit = min(half_size.x, half_size.y);
        float radius = min(vShape.x, limit);
        float stroke = min(vShape.w, limit);
        vec2 q = abs(vPosition - (vRect.xy + half_size)) - half_size + radius;
        float inside = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - radius;
        float edge = abs(inside + stroke * 0.5) - stroke * 0.5;
        fragColor = vColor0 * clamp(0.5 - edge * viewport.z, 0.0, 1.0);
    }
}
