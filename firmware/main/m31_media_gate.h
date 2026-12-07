#ifndef M31_MEDIA_GATE_H
#define M31_MEDIA_GATE_H

typedef enum {
    M31_ACOUSTIC_NONE,
    M31_ACOUSTIC_MUSIC,
    M31_ACOUSTIC_STORY,
    M31_ACOUSTIC_DENIAL,
    M31_ACOUSTIC_GREETING,
    M31_ACOUSTIC_CAPABILITIES,
    M31_ACOUSTIC_STOP,
    M31_ACOUSTIC_CONTINUE,
    M31_ACOUSTIC_GOODBYE,
    M31_ACOUSTIC_CLASSES,
    M31_ACOUSTIC_CHOICE,
} m31_acoustic_class_t;

/* Experimental offer-only gate. An affirmative user response is still needed. */
static inline m31_acoustic_class_t m31_media_offer_gate(m31_acoustic_class_t winner,
                                                       float score, float margin,
                                                       int start, int end, int frames,
                                                       int input_peak, float denial_gap)
{
    if (winner != M31_ACOUSTIC_MUSIC && winner != M31_ACOUSTIC_STORY) return M31_ACOUSTIC_NONE;
    if (frames < 8 || frames > 45 || input_peak < 2500) return M31_ACOUSTIC_NONE;
    if (start < 0 || start > 4 || end < start || end >= frames) return M31_ACOUSTIC_NONE;
    /* Span coverage floor: 0.45 of the frames (was 0.55). The story capture
       covered 19/37 = 0.51 and the old floor rejected a strong STORY match. */
    if ((end - start + 1) * 20 < frames * 9) return M31_ACOUSTIC_NONE;
    if (!(score >= -2.45f && denial_gap >= 0.50f)) return M31_ACOUSTIC_NONE;
    if (margin >= 0.50f) return winner;
    if (margin >= 0.30f) return M31_ACOUSTIC_CHOICE;
    return M31_ACOUSTIC_NONE;
}

#endif
