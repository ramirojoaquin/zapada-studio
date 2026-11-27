#version 440
// Modos: 0 forma sólida o en degradado, 1 a 3 máscara (canal rojo, verde o azul) teñida con el degradado,
// 4 imagen premultiplicada con opacidad, 5 la misma imagen leída transpuesta (x de pantalla recorre las filas de la
// textura, y de pantalla sus columnas).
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
    } else {
        fragColor = texture(source, vUv.yx) * vColor0.a;
    }
}
