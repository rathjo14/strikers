#ifndef _FERENDER_H_
#define _FERENDER_H_

#include "NL/gl/glMatrixStack.h"
#include "NL/nlColour.h"

void ConvertColour(nlColour&, const nlFloatColour&);

class TLImageInstance;
class TLTextInstance;
class FEScene;
class FEPresentation;
class TLComponentInstance;
class TLSlide;
class TLInstance;

class FERender
{
public:
    static unsigned char RenderImageInstance(const TLImageInstance* pTLImageInstance);
    static void RenderTextInstance(TLTextInstance* textInstance);
    static void RenderScene(FEScene* scene);
    static void RenderPresentation(const FEPresentation* presentation);
    static void RenderComponentInstance(TLComponentInstance* componentInstance);
    static void RenderSlide(const TLSlide* pTLSlide);
    static void RenderTimeLineAsset(TLInstance* pTLInstance, float fCurrentTime);
    static void PopTransformMatrix();
    static void PushTransformMatrix(const TLInstance* instance);
    static void Initialize();
    static void Cleanup();
    static void CalculateCurrentAssetColour(const TLInstance* instance);

    static GLMatrixStack* m_pMatrixStack;
    static FEScene* m_pRenderScene;
};

// PORT: a whole scene's opacity, 0 to 1, multiplied into everything it draws.
void PortFESceneSetOpacity(const FEScene* scene, float opacity);
void PortFESceneForget(const FEScene* scene);

// PORT: solid rectangles drawn along with an instance, in its space and at its opacity, so they
// move and fade with it: the captain screen's stat bars hang off their labels this way. `rects` is
// kept, not copied. A count of 0 takes the instance's rectangles off, which has to happen before
// the instance is freed.
struct PortFERect
{
    float x0, y0, x1, y1;
    nlColour colour;
};
void PortFESetRects(const TLInstance* owner, const PortFERect* rects, int count);
void PortFEForgetRects();

#endif // _FERENDER_H_
