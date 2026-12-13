/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Does DirectWrite render a glyph at the fractional position it was asked for?
   WebView2 (Skia) asks for each glyph at quarter-pixel offsets through the run
   transform. Natural rendering modes must move the glyph's ink by that offset;
   GDI-compatible and aliased modes snap to whole pixels. */
#define COBJMACROS
#include <windows.h>
#include <initguid.h>
#include <dwrite_2.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

static int passed, failed;

static void check(int ok, const char *what, double got, double want)
{
    printf("%s %s: got %.3f, want %.3f\n", ok ? "PASS" : "FAIL", what, got, want);
    if (ok) passed++; else failed++;
}

/* Left edge of the stem of 'l' on its middle row, in pixels from the run origin:
   the first inked pixel plus the part of it the ink does not cover. */
static double stem_edge(IDWriteFactory2 *factory, IDWriteFontFace *face, UINT16 glyph,
        DWRITE_RENDERING_MODE mode, float dx, float origin_x)
{
    DWRITE_GLYPH_RUN run = {0};
    DWRITE_MATRIX m = {1.0f, 0.0f, 0.0f, 1.0f, dx, 0.0f};
    IDWriteGlyphRunAnalysis *analysis;
    double edge = NAN;
    float advance = 0.0f;
    BYTE *alpha, *row;
    RECT rect;
    int x, width, height;
    HRESULT hr;

    run.fontFace = face;
    run.fontEmSize = 14.0f;
    run.glyphCount = 1;
    run.glyphIndices = &glyph;
    run.glyphAdvances = &advance;
    hr = IDWriteFactory2_CreateGlyphRunAnalysis(factory, &run, &m, mode, DWRITE_MEASURING_MODE_NATURAL,
            DWRITE_GRID_FIT_MODE_ENABLED, DWRITE_TEXT_ANTIALIAS_MODE_GRAYSCALE, origin_x, 20.0f, &analysis);
    if (FAILED(hr)) return NAN;
    IDWriteGlyphRunAnalysis_GetAlphaTextureBounds(analysis, DWRITE_TEXTURE_ALIASED_1x1, &rect);
    width = rect.right - rect.left;
    height = rect.bottom - rect.top;
    if (width > 0 && height > 0)
    {
        alpha = calloc(width, height);
        IDWriteGlyphRunAnalysis_CreateAlphaTexture(analysis, DWRITE_TEXTURE_ALIASED_1x1, &rect, alpha, width * height);
        row = alpha + (height / 2) * width;
        for (x = 0; x < width; x++)
            if (row[x])
            {
                edge = rect.left + x + 1.0 - row[x] / 255.0 - origin_x;
                break;
            }
        free(alpha);
    }
    IDWriteGlyphRunAnalysis_Release(analysis);
    return edge;
}

int wmain(void)
{
    static const float offsets[] = {0.25f, 0.5f, 0.75f};
    IDWriteFactory2 *factory;
    IDWriteFontCollection *collection;
    IDWriteFontFamily *family;
    IDWriteFont *font;
    IDWriteFontFace *face;
    UINT32 index, codepoint = 'l';
    UINT16 glyph;
    BOOL exists;
    double base, shifted, shift;
    char what[96];
    unsigned int i;

    if (FAILED(DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED, &IID_IDWriteFactory2, (IUnknown **)&factory)))
        { printf("FAIL no IDWriteFactory2\nRESULT passed=0 failed=1\n"); return 1; }
    IDWriteFactory2_GetSystemFontCollection(factory, &collection, FALSE);
    if (FAILED(IDWriteFontCollection_FindFamilyName(collection, L"Tahoma", &index, &exists)) || !exists)
        { printf("FAIL no Tahoma\nRESULT passed=0 failed=1\n"); return 1; }
    IDWriteFontCollection_GetFontFamily(collection, index, &family);
    IDWriteFontFamily_GetFirstMatchingFont(family, DWRITE_FONT_WEIGHT_NORMAL, DWRITE_FONT_STRETCH_NORMAL,
            DWRITE_FONT_STYLE_NORMAL, &font);
    IDWriteFont_CreateFontFace(font, &face);
    IDWriteFontFace_GetGlyphIndices(face, &codepoint, 1, &glyph);

    /* Natural modes: the ink follows a quarter-pixel offset in the transform and in the origin. */
    base = stem_edge(factory, face, glyph, DWRITE_RENDERING_MODE_NATURAL_SYMMETRIC, 0.0f, 10.0f);
    for (i = 0; i < ARRAYSIZE(offsets); i++)
    {
        shifted = stem_edge(factory, face, glyph, DWRITE_RENDERING_MODE_NATURAL_SYMMETRIC, offsets[i], 10.0f);
        shift = shifted - base;
        sprintf(what, "natural symmetric, transform offset %.2f moves the stem", offsets[i]);
        check(fabs(shift - offsets[i]) < 0.05, what, shift, offsets[i]);
        shifted = stem_edge(factory, face, glyph, DWRITE_RENDERING_MODE_NATURAL, 0.0f, 10.0f + offsets[i]);
        shift = shifted + offsets[i] - base;
        sprintf(what, "natural, origin %.2f moves the stem", 10.0f + offsets[i]);
        check(fabs(shift - offsets[i]) < 0.05, what, shift, offsets[i]);
    }

    /* GDI classic keeps whole pixels: a 0.25 offset rounds to no movement, 0.75 to one pixel. */
    base = stem_edge(factory, face, glyph, DWRITE_RENDERING_MODE_GDI_CLASSIC, 0.0f, 10.0f);
    shift = stem_edge(factory, face, glyph, DWRITE_RENDERING_MODE_GDI_CLASSIC, 0.25f, 10.0f) - base;
    check(fabs(shift) < 0.01, "GDI classic, offset 0.25 stays on the pixel", shift, 0.0);
    shift = stem_edge(factory, face, glyph, DWRITE_RENDERING_MODE_GDI_CLASSIC, 0.75f, 10.0f) - base;
    check(fabs(shift - 1.0) < 0.01, "GDI classic, offset 0.75 rounds to the next pixel", shift, 1.0);

    printf("RESULT passed=%d failed=%d\n", passed, failed);
    return failed ? 1 : 0;
}
