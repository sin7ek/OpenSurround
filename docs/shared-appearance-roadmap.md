# Shared appearance roadmap

OpenAcoustic Lab v0.5.1 introduces Midnight, Graphite, OLED Black, Deep Blue, Forest and Light palettes, local font preferences, density, navigation position and content width. OpenSurround should adopt these same palettes while preserving its existing appearance options and preferences.

## OpenSurround follow-up
- Locate the current production WebUI and appearance settings on main / reference-platform branch (not yet located by code search).
- Extract shared palette tokens, including semantic chart colors and accessibility contrast checks.
- Preserve existing background, typography, spacing and navigation settings; migrate preferences without overwriting user choices.
- Bundle appropriately licensed local fonts for offline operation, with system fallback; no external CDN requirement.
- Verify both dashboards at desktop, ultrawide and mobile widths, including chart contrast and browser navigation.
- Keep standalone OpenAcoustic independent of surround engine; share presentation assets, not runtime dependencies.

## OpenAcoustic next
- Approved companion logo as header, favicon and app icon; use original approved artwork.
- Sessions, structured device settings and protected baselines.
- Bass management comparisons, free-form phase/gain/crossover candidates, stereo L/R measurement comparison.
- Native, Docker and Home Assistant deployment; USB capture access and authentication.

No change to the main branch is implied by this roadmap.
