/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef HUSK_TL_MEMORY_DEBUG_H
#define HUSK_TL_MEMORY_DEBUG_H

#ifndef HUSK_TL_MEMORY_DEBUG
#define HUSK_TL_MEMORY_DEBUG 0
#endif

#if HUSK_TL_MEMORY_DEBUG
void tl_mm_debug_sample(void);
void tl_asset_debug_sample(void);
#endif

#endif
