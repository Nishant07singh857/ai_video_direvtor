"""Built-in template library: 100-200 ready templates, recipe-generated.

Every template is a real usable structure (slots with roles/timing/text
placeholders, transitions, colour grade, pacing, music mood, aspect)
that applies to the user's own photos/videos through the template flow
or the auto pro-editor.  Templates are generated deterministically from
parameterised recipes (category x style variant), seeded into the DB on
first apply, and searchable via the catalog API.

Honesty: preview cards are labelled gradient/style cards, NOT rendered
previews of the user's footage.  ``preview_kind`` says so explicitly.
Business templates always carry an offer/price slot and a CTA slot
(call / WhatsApp / visit).
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.template import VideoTemplate
from app.services import editing_rulebook as rb

# (slug, display name, group, mood, music_mood, default texts)
_CATEGORIES: list[tuple[str, str, str, str, str, list[str]]] = [
    # Business
    ("company-intro", "Company Intro", "business", "business", "corporate", ["Company Naam", "Hum Kya Karte Hain", "Call Karo"]),
    ("product-launch", "Product Launch", "business", "business", "energetic", ["Naya Product Aa Gaya", "Khaas Baat", "Abhi Order Karo"]),
    ("sale-offer", "Sale Offer", "business", "business", "energetic", ["Badi Sale", "50% Tak Off", "Aaj Hi Aao"]),
    ("discount-offer", "Discount Offer", "business", "business", "happy", ["Discount Dhamaka", "Sirf Aaj", "WhatsApp Karo"]),
    ("shop-promo", "Shop Promo", "business", "business", "happy", ["Hamari Dukan", "Sabse Sasta", "Visit Karo"]),
    ("restaurant-menu", "Restaurant Menu", "business", "happy", "happy", ["Aaj Ka Special", "Menu Price", "Order Karo"]),
    ("real-estate", "Real Estate", "business", "business", "corporate", ["Sapno Ka Ghar", "Price Aur Location", "Site Visit Book Karo"]),
    ("salon-spa", "Salon & Spa", "business", "romantic", "calm", ["Glow Up Time", "Offer Price", "Booking Karo"]),
    ("gym-fitness", "Gym Fitness", "business", "motivational", "energetic", ["Fit Bano", "Membership Offer", "Free Trial Lo"]),
    ("coaching-admission", "Coaching Admission", "business", "motivational", "corporate", ["Admission Open", "Fees Aur Batch", "Call Karo"]),
    ("hospital-clinic", "Hospital / Clinic", "business", "business", "calm", ["Sehat Ka Dhyaan", "Doctor Timing", "Appointment Lo"]),
    ("hotel-promo", "Hotel Promo", "business", "travel", "calm", ["Ruko Aaram Se", "Room Price", "Book Karo"]),
    ("car-showroom", "Car Showroom", "business", "business", "energetic", ["Nayi Gaadi", "EMI Offer", "Test Drive Lo"]),
    ("jewellery", "Jewellery", "business", "romantic", "calm", ["Sunehra Collection", "Khaas Daam", "Dukan Par Aao"]),
    ("fashion-store", "Fashion Store", "business", "happy", "energetic", ["New Fashion", "Price Drop", "Shopping Karo"]),
    ("electronics", "Electronics", "business", "business", "energetic", ["Latest Gadget", "Offer Price", "Abhi Kharido"]),
    ("grocery-store", "Grocery Store", "business", "happy", "happy", ["Roz Ka Samaan", "Sasta Daam", "Order Karo"]),
    ("coaching-results", "Coaching Results", "business", "motivational", "energetic", ["Topper Students", "Result Dhamaka", "Admission Lo"]),
    ("job-hiring", "Job Hiring", "business", "business", "corporate", ["Hiring Chal Rahi Hai", "Salary Aur Kaam", "Apply Karo"]),
    ("testimonial", "Testimonial / Review", "business", "happy", "calm", ["Customer Kya Kehte Hain", "5 Star Review", "Tum Bhi Aao"]),
    ("before-after", "Before / After", "business", "motivational", "energetic", ["Pehle", "Baad Me", "Result Dekho"]),
    ("price-list", "Price List", "business", "business", "happy", ["Price List", "Sabse Kam Daam", "Call Karo"]),
    ("festival-offer", "Festival Offer", "business", "happy", "festive", ["Tyohar Offer", "Khaas Discount", "Jaldi Aao"]),
    ("grand-opening", "Grand Opening", "business", "happy", "festive", ["Grand Opening", "Pehle Din Offer", "Zaroor Aana"]),
    ("anniversary-sale", "Anniversary Sale", "business", "happy", "festive", ["Anniversary Sale", "Dhamaka Offer", "Aaj Hi Aao"]),
    ("clearance-sale", "Clearance Sale", "business", "business", "energetic", ["Clearance Sale", "Stock Khatm", "Last Chance"]),
    # Marketing / Ads
    ("instagram-reel-ad", "Instagram Reel Ad", "marketing", "happy", "energetic", ["Ruko! Ye Dekho", "Offer", "Swipe / DM Karo"]),
    ("youtube-ad", "YouTube Ad", "marketing", "business", "corporate", ["Problem Kya Hai", "Solution", "Link Par Click Karo"]),
    ("whatsapp-promo", "WhatsApp Promo", "marketing", "happy", "happy", ["Khaas Offer", "Price", "WhatsApp Par Order Karo"]),
    ("lead-generation", "Lead Generation", "marketing", "business", "corporate", ["Free Demo", "Fayda", "Form Bharo"]),
    ("app-download", "App Download", "marketing", "business", "energetic", ["Naya App", "Features", "Download Karo"]),
    ("website-visit", "Website Visit", "marketing", "business", "corporate", ["Website Dekho", "Khaas Baat", "Visit Karo"]),
    ("limited-time-offer", "Limited Time Offer", "marketing", "business", "energetic", ["Sirf Kuch Ghante", "Offer Khatm Hone Wala", "Abhi Lo"]),
    ("flash-sale", "Flash Sale", "marketing", "happy", "energetic", ["Flash Sale", "Daam Gir Gaya", "Jaldi Karo"]),
    ("new-arrival", "New Arrival", "marketing", "happy", "happy", ["Naya Aa Gaya", "Dekho Khaas", "Order Karo"]),
    ("best-seller", "Best Seller", "marketing", "happy", "happy", ["Sabse Zyada Bikta Hai", "Review", "Tum Bhi Lo"]),
    ("combo-offer", "Combo Offer", "marketing", "happy", "happy", ["Combo Offer", "Ek Ke Saath Ek Free", "Abhi Lo"]),
    ("free-trial", "Free Trial", "marketing", "business", "calm", ["Free Trial", "Bina Paise Try Karo", "Shuru Karo"]),
    ("booking-open", "Booking Open", "marketing", "business", "corporate", ["Booking Open", "Seat Limited", "Book Karo"]),
    # Travel
    ("trip-memories", "Trip Memories", "travel", "travel", "happy", ["Hamari Trip", "Yaadein", "Phir Chalenge"]),
    ("tour-package", "Tour Package", "travel", "travel", "happy", ["Tour Package", "Price Aur Din", "Book Karo"]),
    ("honeymoon", "Honeymoon", "travel", "romantic", "romantic", "Pyaar Bhara Safar".split("|") + ["Khaas Jagah", "Yaadein"]),
    ("family-trip", "Family Trip", "travel", "happy", "happy", ["Family Trip", "Masti", "Yaadein"]),
    ("adventure-trip", "Adventure", "travel", "motivational", "energetic", ["Adventure Time", "Thrill", "Chalo"]),
    ("beach-trip", "Beach Trip", "travel", "travel", "calm", ["Samundar Kinare", "Sukoon", "Phir Aayenge"]),
    ("mountain-trip", "Mountain Trip", "travel", "travel", "calm", ["Pahado Me", "Thandi Hawa", "Safar"]),
    ("city-tour", "City Tour", "travel", "travel", "happy", ["Sheher Ki Sair", "Khaas Jagah", "Dekho"]),
    ("food-tour", "Food Tour", "travel", "happy", "happy", ["Khaana Peena", "Best Taste", "Try Karo"]),
    ("flight-offer", "Flight Offer", "travel", "business", "energetic", ["Flight Offer", "Sasta Ticket", "Book Karo"]),
    ("cab-taxi", "Cab / Taxi", "travel", "business", "happy", ["Cab Book Karo", "Rate", "Call Karo"]),
    ("resort-promo", "Resort Promo", "travel", "travel", "calm", ["Resort Stay", "Package Price", "Book Karo"]),
    # Personal / Social
    ("birthday", "Birthday", "personal", "happy", "festive", ["Janamdin Mubarak", "Cake Aur Masti", "Party"]),
    ("wedding", "Wedding", "personal", "romantic", "romantic", ["Shaadi Mubarak", "Khaas Pal", "Nayi Shuruaat"]),
    ("engagement", "Engagement", "personal", "romantic", "romantic", ["Sagai Mubarak", "Angoothi", "Khaas Din"]),
    ("anniversary", "Anniversary", "personal", "romantic", "romantic", ["Saalgirah Mubarak", "Yaadein", "Pyaar"]),
    ("baby-shower", "Baby Shower", "personal", "happy", "happy", ["Nanha Mehman", "Khushi", "Duaayein"]),
    ("kids-kahani", "Kids Kahani", "personal", "kids", "happy", ["Aaj Ki Kahani", "Kya Hua Phir", "Seekh"]),
    ("motivational-quote", "Motivational Quote", "personal", "motivational", "calm", ["Himmat Rakho", "Mehnat Rang Layegi", "Jeet Pakki"]),
    ("devotional", "Devotional / Bhajan", "personal", "devotional", "devotional", ["Jai Ho", "Bhajan", "Shanti"]),
    ("news-update", "News Update", "personal", "business", "corporate", ["Badi Khabar", "Poori Jankari", "Dekhte Raho"]),
    ("sports-highlight", "Sports Highlight", "personal", "motivational", "energetic", ["Khel Ka Pal", "Best Shot", "Jeet"]),
    ("music-dance", "Music / Dance", "personal", "happy", "energetic", ["Dance Time", "Beat Par", "Masti"]),
    ("photography-portfolio", "Photography Portfolio", "personal", "cinematic", "calm", ["Meri Photography", "Best Shots", "Booking Karo"]),
    ("resume-intro", "Resume Intro", "personal", "business", "corporate", ["Mera Naam", "Meri Khaasiyat", "Sampark Karo"]),
    ("podcast-clip", "Podcast Clip", "personal", "business", "calm", ["Khaas Baat", "Suniye", "Poora Episode Dekho"]),
    ("gaming-highlight", "Gaming Highlight", "personal", "motivational", "energetic", ["Gaming Moment", "Best Play", "GG"]),
    ("recipe-food", "Recipe / Food", "personal", "happy", "happy", ["Aaj Ki Recipe", "Banana Seekho", "Kha Kar Dekho"]),
    ("diy", "DIY", "personal", "happy", "happy", ["Khud Banao", "Step By Step", "Try Karo"]),
    ("unboxing", "Unboxing", "personal", "happy", "energetic", ["Unboxing", "Andar Kya Hai", "Review"]),
    ("product-review", "Product Review", "personal", "business", "happy", ["Review Time", "Achha Bura", "Lena Chahiye?"]),
    # 3D style
    ("kids-3d-kahani", "Kids 3D Kahani", "3d_animation", "kids", "happy", ["3D Kahani", "Kya Hua Phir", "Seekh"]),
    ("3d-product-spin", "3D Product Spin", "3d_animation", "business", "energetic", ["3D Me Dekho", "Har Angle", "Order Karo"]),
    ("3d-photo-parallax", "3D Photo Parallax", "3d_animation", "cinematic", "calm", ["Photo Zinda Ho Gayi", "3D Effect", "Yaadein"]),
    ("3d-title-intro", "3D Title Intro", "3d_animation", "cinematic", "energetic", ["Channel Naam", "3D Intro", "Shuru Karte Hain"]),
    # Instagram trending formats (research 2026-12-26: TrendRundown
    # Dec 25 2026 reel trends, UGC format guides, viral-format studies.
    # Formats/structures only — no copied audio/assets/text.)
    ("ig-year-recap", "IG Year Recap 12 Months", "instagram_trending", "happy", "happy", ["Is Saal Kuch Khaas Nahi Kiya?", "Har Mahina Ek Pal", "Saal Bhar Gaya"]),
    ("ig-photo-inside-photo", "IG Photo Inside Photo Zoom", "instagram_trending", "cinematic", "calm", ["Ek Photo Ke Andar", "Aur Andar", "Loop Wapas Shuru"]),
    ("ig-beat-sync", "IG Beat Sync Best Work", "instagram_trending", "happy", "energetic", ["Best Kaam", "Beat Par Cut", "Sabse Best Aakhir Me"]),
    ("ig-grwm", "IG GRWM Get Ready", "instagram_trending", "happy", "happy", ["Taiyaar Hote Hain", "Step By Step", "Final Look"]),
    ("ig-pov-walk", "IG POV Walkthrough", "instagram_trending", "travel", "happy", ["POV: Tum Yahan Ho", "Chalte Chalte", "Ye Jagah Dekho"]),
    ("ig-day-in-life", "IG Day In My Life", "instagram_trending", "happy", "happy", ["Mera Ek Din", "Subah Se Raat", "Kal Phir Milte Hain"]),
    ("ig-before-after-rewind", "IG Before After Rewind", "instagram_trending", "motivational", "energetic", ["Result Pehle Dekho", "Ab Shuruaat Se", "Badlav Saaf Hai"]),
    ("ig-stop-doing-this", "IG Stop Doing This", "instagram_trending", "business", "energetic", ["Ye Galti Band Karo", "Iske Badle Ye Karo", "Farak Dekho"]),
    ("ig-myth-vs-fact", "IG Myth Vs Fact", "instagram_trending", "business", "corporate", ["Ye Baat Jhooth Hai", "Asli Sach Ye Hai", "Ab Samjhe?"]),
    ("ig-comment-reply", "IG Comment Reply", "instagram_trending", "happy", "happy", ["Tumne Poochha Tha", "Jawab Ye Raha", "Aur Sawal Bhejo"]),
    ("ig-ranking-countdown", "IG Ranking Countdown", "instagram_trending", "happy", "energetic", ["Top 5 Ranking", "Number 3 Par", "Number 1 Ye Hai"]),
    ("ig-this-vs-that", "IG This Vs That", "instagram_trending", "happy", "energetic", ["Ye Ya Wo?", "Dono Ka Farak", "Tum Kya Chunoge?"]),
    ("ig-silent-text-story", "IG Silent Text Story", "instagram_trending", "cinematic", "calm", ["Bina Bole Kahani", "Text Hi Sab Kahega", "Aakhir Tak Dekho"]),
    ("ig-delayed-payoff", "IG Delayed Payoff Reveal", "instagram_trending", "happy", "energetic", ["Aakhir Me Dhamaka", "Thoda Ruko", "Ye Raha Reveal"]),
    ("ig-award-best-of", "IG Award Best Of", "instagram_trending", "happy", "festive", ["Best Of Award", "Teesra Sthan", "Pehla Sthan Ye"]),
    ("ig-3-step-tutorial", "IG 3 Step Tutorial", "instagram_trending", "business", "happy", ["3 Step Me Seekho", "Step 2 Dhyaan Se", "Ho Gaya!"]),
    ("ig-problem-solution", "IG Problem Solution UGC", "instagram_trending", "business", "energetic", ["Ye Pareshani Hai?", "Hal Ye Raha", "Ab Aaram Hai"]),
    ("ig-pack-order", "IG Pack An Order", "instagram_trending", "happy", "happy", ["Order Pack Karte Hain", "Dhyaan Se Bandha", "Bhej Diya!"]),
    ("ig-photo-dump", "IG Photo Dump", "instagram_trending", "happy", "happy", ["Photo Dump", "Kuch Yaadein", "Sabse Pyaari Wali"]),
    ("ig-lyric-text", "IG Lyric Text Reel", "instagram_trending", "romantic", "romantic", ["Dil Ki Baat", "Shabd Shabd", "Mehsoos Karo"]),
    ("ig-comedy-skit", "IG Comedy Skit POV", "instagram_trending", "happy", "energetic", ["POV: Jab Aisa Hota Hai", "Phir Kya Hua", "Hansi Rukegi Nahi"]),
    ("ig-carousel-reel", "IG Educational Carousel Reel", "instagram_trending", "business", "corporate", ["5 Baatein Seekho", "Teesri Baat Khaas", "Save Kar Lo"]),
    ("ig-faceless-voiceover", "IG Faceless Voiceover", "instagram_trending", "cinematic", "calm", ["Bina Chehre Kahani", "Awaaz Suno", "Seekh Ye Mili"]),
    ("ig-timelapse", "IG Timelapse Transformation", "instagram_trending", "motivational", "energetic", ["2 Ghante 15 Second Me", "Badlav Dekho", "Final Result"]),
    # Photo-card beat templates (research 2027-01-01: numbered
    # photo-slot CapCut/IG format — intro text line, then photo 1..6
    # cards on solid colours, hard beat cuts.  Structure only,
    # original texts/colours, no copied audio/assets.)
    ("ig-photo-card-beat", "IG Photo Card Beat", "instagram_trending", "happy", "energetic", ["Ruko, Ye Pal Dekho", "Photo 1", "Photo 2", "Photo 3", "Photo 4", "Photo 5", "Photo 6"]),
    ("shop-photo-card", "Shop Photo Card Offer", "business", "happy", "energetic", ["Hamari Dukan Dekho", "Photo 1 - Naya Stock", "Photo 2 - Best Quality", "Photo 3 - Sabse Sasta", "Photo 4 - Customer Pasand", "50% Tak Off", "WhatsApp Par Order Karo"]),
    ("coaching-photo-card", "Coaching Photo Card Admission", "business", "motivational", "energetic", ["Admission Open Hai", "Photo 1 - Classroom", "Photo 2 - Teacher", "Photo 3 - Notes", "Photo 4 - Result", "Fees Par Khaas Offer", "Free Demo Class Lo"]),
    ("travel-photo-card", "Travel Photo Card Memories", "travel", "travel", "happy", ["Safar Shuru", "Photo 1", "Photo 2", "Photo 3", "Photo 4", "Photo 5", "Phir Chalenge"]),
]

_PHOTO_CARD_CATS = {"ig-photo-card-beat", "shop-photo-card",
                    "coaching-photo-card", "travel-photo-card"}
_CARD_COLORS = ["#111827", "#facc15", "#38bdf8", "#2563eb",
                "#a855f7", "#ef4444", "#7f1d1d"]

# Style variants: (suffix, aspect, duration, slot_count, pace, transition, grade, three_d)
_VARIANTS: list[tuple[str, str, float, int, str, str, str, bool]] = [
    ("reel-fast", "9:16", 15.0, 5, "fast", "dissolve", "vibrant", False),
    ("reel-story", "9:16", 30.0, 6, "normal", "fade", "happy", False),
    ("youtube", "16:9", 30.0, 6, "normal", "dissolve", "cinematic", False),
    ("square-post", "1:1", 15.0, 4, "normal", "fade", "warm", False),
]
_3D_VARIANTS: list[tuple[str, str, float, int, str, str, str, bool]] = [
    ("reel-3d", "9:16", 20.0, 5, "normal", "cube_flip", "vibrant", True),
    ("youtube-3d", "16:9", 30.0, 6, "normal", "perspective_zoom", "cinematic", True),
    ("square-3d", "1:1", 15.0, 4, "fast", "page_turn", "happy", True),
    ("reel-3d-slow", "9:16", 30.0, 5, "slow", "cube_flip", "warm", True),
]
_GRADES = {
    "vibrant": {"saturation": 1.35, "contrast": 1.08},
    "happy": {"saturation": 1.3, "brightness": 0.03},
    "cinematic": {"saturation": 0.92, "contrast": 1.12},
    "warm": {"saturation": 1.15, "temperature": "warm"},
}
_GRADIENTS = [
    ["#f59e0b", "#ef4444"], ["#06b6d4", "#3b82f6"], ["#a855f7", "#ec4899"],
    ["#22c55e", "#14b8a6"], ["#f97316", "#eab308"], ["#6366f1", "#a855f7"],
]
_ROLES = ["hook", "development", "development", "climax", "climax", "resolution"]


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def build_catalog() -> list[dict[str, Any]]:
    catalog: list[dict[str, Any]] = []
    for ci, (cat_slug, name, group, mood, music, texts) in enumerate(_CATEGORIES):
        # 102 categories = 200 templates (98 x 2 variants + 4 photo-card
        # single-variant; incl. 25 instagram_trending = 50).
        # Variant A is always a vertical reel; variant B rotates
        # YouTube/square so every aspect is covered across the library.
        if cat_slug in _PHOTO_CARD_CATS:
            # Intro line + 6 numbered photo cards, 12s beat pacing.
            variants = [("reel", "9:16", 12.0, 7, "fast",
                         "hard_cut", "vibrant", False)]
        elif group == "3d_animation":
            # Rotate B through youtube/square/slow so reel-3d-slow
            # (pace=slow) is actually selectable (audit P2-5).
            variants = [_3D_VARIANTS[0], _3D_VARIANTS[1 + ci % 3]]
        elif group == "instagram_trending":
            # Instagram = vertical reel dono variants (fast 15s / story 30s)
            variants = [_VARIANTS[0], _VARIANTS[1]]
        else:
            variants = [_VARIANTS[ci % 2], _VARIANTS[2 + ci % 2]]
        for vi, (suffix, aspect, duration, slot_count, pace, transition,
                 grade_name, three_d) in enumerate(variants):
            slug = f"{cat_slug}-{suffix}"
            genre = rb.genre_for(mood, group, cat_slug)
            is_nested = cat_slug == "ig-photo-inside-photo"

            def _slot_transitions(durs: list[float]) -> list[dict[str, Any]]:
                trans_list: list[dict[str, Any]] = []
                visible_cursor = 0.0
                for i in range(slot_count):
                    role = _ROLES[min(i * len(_ROLES) // slot_count,
                                      len(_ROLES) - 1)]
                    if i == 0:
                        role = "hook"
                    if i == slot_count - 1:
                        role = "resolution"
                    if i == slot_count - 1:
                        # No dead transition on the last slot.
                        trans_list.append({
                            "type": "none", "duration": 0.0,
                            "why": "Last slot hai, aage koi clip nahi"})
                        continue
                    next_role = ("resolution" if i == slot_count - 2 else
                                 "climax" if i == slot_count - 3 else "scene")
                    trans = rb.transition_for(
                        i, slot_count, role=role, next_role=next_role,
                        genre=genre,
                        # Template ki advertised transition har slot
                        # par honor hoti hai, sirf 3D par nahi.
                        explicit_style=transition,
                        timeline_time=visible_cursor)
                    tdur = min(float(trans["duration"]),
                               0.45 * min(durs[i], durs[i + 1]))
                    if is_nested:
                        trans = {"type": "none", "duration": 0.0,
                                 "why": "seamless loop: last frame = first "
                                        "frame, transition ki zaroorat nahi"}
                        tdur = 0.0
                    trans_list.append({"type": trans["type"],
                                       "duration": round(tdur, 3),
                                       "why": trans["why"]})
                    visible_cursor += durs[i] - tdur
                return trans_list

            # Advertised duration = FINAL duration.  Xfade overlaps
            # shrink the timeline, so slot durations are compensated
            # by the total overlap (audit P2-5: 15s template 14.1s
            # banta tha).  Pace shapes the pacing curve.
            slot_durs = rb.pacing_durations(slot_count, duration, genre,
                                            pace=pace)
            transitions = _slot_transitions(slot_durs)
            overlap = sum(t["duration"] for t in transitions)
            if overlap > 0:
                slot_durs = rb.pacing_durations(
                    slot_count, duration + overlap, genre, pace=pace)
                transitions = _slot_transitions(slot_durs)
                overlap = sum(t["duration"] for t in transitions)
                # Rounding drift: last slot absorbs it so
                # sum(slots) - overlap == advertised exactly.
                drift = round(duration - (sum(slot_durs) - overlap), 3)
                slot_durs[-1] = round(slot_durs[-1] + drift, 3)
            slots = []
            cursor = 0.0
            for i in range(slot_count):
                role = _ROLES[min(i * len(_ROLES) // slot_count, len(_ROLES) - 1)]
                if i == 0:
                    role = "hook"
                if i == slot_count - 1:
                    role = "resolution"
                text = texts[min(i * len(texts) // slot_count, len(texts) - 1)]
                slot_kind = "scene"
                if group in ("business", "marketing"):
                    if i == slot_count - 1:
                        slot_kind, text = "cta", texts[-1]
                    elif i == slot_count - 2:
                        slot_kind = "offer_price"
                trans = transitions[i]
                tp = rb.text_plan(text, genre=genre, role=role)
                # Photo-inside-photo is a real nested composite with a
                # seamless loop zoom, not Ken Burns + xfade: every slot
                # carries the nested_zoom effect and NO transition
                # (the loop frame matches, so the cut is invisible).
                nested_zoom = (
                    {"inner_scale": 0.5, "levels": 5,
                     "border_frac": 0.012, "seamless_loop": True}
                    if is_nested else None)
                photo_card = (
                    {"color": _CARD_COLORS[i % len(_CARD_COLORS)],
                     "label": text, "intro": i == 0,
                     "photo_number": i}
                    if cat_slug in _PHOTO_CARD_CATS else None)
                slots.append({
                    "slot_index": i,
                    "duration": slot_durs[i],
                    "start": round(cursor, 3),
                    "role": role,
                    "slot_kind": slot_kind,
                    "aspect_ratio": aspect,
                    "target_theme": cat_slug,
                    "text_placeholder": text,
                    "transition": trans,
                    "color": _GRADES[grade_name],
                    "effect": ([{"type": "PARALLAX_3D", "intensity": 0.6}]
                               if three_d else None),
                    "nested_zoom": nested_zoom,
                    "photo_card": photo_card,
                    "genre": genre,
                    "text_plan": tp,
                    "punch_in": rb.punch_in_for(i, genre=genre, role=role),
                    "speed_ramp": rb.speed_ramp_for(role, genre),
                    "sfx_cue": ("impact" if role == "climax" else
                                "pop" if role in ("hook", "resolution")
                                else "whoosh"),
                    "visual_change_deadline": round(
                        cursor + rb.profile(genre)["visual_change_max"], 3),
                })
                cursor += slot_durs[i] - trans["duration"]
            catalog.append({
                "slug": slug,
                "name": f"{name} — {suffix.replace('-', ' ').title()}",
                "category": cat_slug,
                "category_name": name,
                "group": group,
                "section": ("instagram" if group == "instagram_trending" else "library"),
                "description": f"{name} ke liye ready template ({aspect}, "
                               f"{int(duration)}s, {pace} pace)",
                "aspect_ratio": aspect,
                "duration_seconds": duration,
                "final_duration_seconds": round(cursor, 3),
                "slot_duration_sum": round(sum(slot_durs), 3),
                "transition_overlap_seconds": round(
                    sum(t["duration"] for t in transitions), 3),
                "slot_count": slot_count,
                "slots": slots,
                "pace": pace,
                "transition": transition,
                "color_grade": grade_name,
                "mood": mood,
                "music_mood": music,
                "three_d": three_d,
                "preview_kind": "style_card",
                "preview_note": "Ye style card hai, rendered preview nahi — "
                                "apply karne par tumhari photo/video lagegi",
                "genre": genre,
                "nested_zoom": cat_slug == "ig-photo-inside-photo",
                "photo_card": cat_slug in _PHOTO_CARD_CATS,
                "beat_sync": cat_slug == "ig-beat-sync",
                "rulebook": rb.rulebook_summary(genre),
                "music_bpm_range": list(rb.profile(genre)["bpm"]),
                "duck_db": rb.profile(genre)["duck_db"],
                "cover_frame": {"slot_index": slot_count - 2
                                if slot_count > 2 else 0,
                                "hook_text": " ".join(texts[0].split()[:3]),
                                "why": "Cover peak/climax slot se, 2-3 shabd"},
                "preview_gradient": _GRADIENTS[(ci + vi) % len(_GRADIENTS)],
                "tags": [cat_slug, group, mood, aspect, suffix] + (["instagram", "reel", "trending"] if group == "instagram_trending" else []),
            })
    return catalog


_CATALOG = build_catalog()
_BY_SLUG = {t["slug"]: t for t in _CATALOG}


def catalog_count() -> int:
    return len(_CATALOG)


def get_catalog_template(slug: str) -> Optional[dict[str, Any]]:
    return _BY_SLUG.get(slug)


def search_catalog(q: str = "", category: str = "", group: str = "",
                   section: str = "",
                   aspect_ratio: str = "", limit: int = 60,
                   offset: int = 0) -> dict[str, Any]:
    items = _CATALOG
    if section:
        items = [t for t in items if t["section"] == section]
    if group:
        items = [t for t in items if t["group"] == group]
    if category:
        items = [t for t in items if t["category"] == category]
    if aspect_ratio:
        items = [t for t in items if t["aspect_ratio"] == aspect_ratio]
    if q:
        needle = q.lower()
        items = [t for t in items if needle in t["name"].lower()
                 or needle in t["category"] or needle in t["group"]
                 or any(needle in tag for tag in t["tags"])]
    total = len(items)
    # Negative limit/offset used to slice from the end (limit=-1
    # returned 195 items); clamp instead of trusting API validation.
    limit = max(0, min(int(limit), 500))
    offset = max(0, int(offset))
    page = items[offset:offset + limit]
    return {
        "templates": [{k: v for k, v in t.items() if k != "slots"} | {
            "slot_count": t["slot_count"]} for t in page],
        "total": total,
        "catalog_total": len(_CATALOG),
        "categories": sorted({t["category"] for t in _CATALOG}),
        "groups": sorted({t["group"] for t in _CATALOG}),
        "sections": sorted({t["section"] for t in _CATALOG}),
    }


async def seed_catalog_template(db: AsyncSession, slug: str) -> VideoTemplate:
    """Idempotently materialise a catalog template as a public DB row."""
    tpl = _BY_SLUG.get(slug)
    if tpl is None:
        raise KeyError(slug)
    name = f"[Catalog] {tpl['name']}"
    existing = (await db.execute(select(VideoTemplate).where(
        VideoTemplate.name == name,
        VideoTemplate.is_public.is_(True)))).scalars().first()
    width, height = {"9:16": (1080, 1920), "16:9": (1920, 1080),
                     "1:1": (1080, 1080)}[tpl["aspect_ratio"]]
    row = VideoTemplate(
        id=uuid.uuid5(uuid.NAMESPACE_URL, f"ai-video-director-catalog:{slug}"),
        name=name,
        description=tpl["description"],
        # Cumulative visible starts (slot durations are unequal and
        # transitions overlap; slot_index*own_duration was a lie).
        beatmap=[s.get("start", 0.0) for s in tpl["slots"]]
        + [tpl["duration_seconds"]],
        media_slots=tpl["slots"],
        global_effects={
            "transitions": {"type": tpl["transition"], "duration": 0.4},
            "color": _GRADES[tpl["color_grade"]],
            "effects": ([{"type": "PARALLAX_3D", "intensity": 0.6}]
                        if tpl["three_d"] else []),
            "rulebook": tpl["rulebook"], "genre": tpl["genre"],
            "music_bpm_range": tpl["music_bpm_range"],
            "duck_db": tpl["duck_db"], "cover_frame": tpl["cover_frame"],
            "source": {"catalog_slug": slug, "category": tpl["category"],
                       "group": tpl["group"], "width": width, "height": height,
                       "music_mood": tpl["music_mood"], "pace": tpl["pace"],
                       "nested_zoom": tpl.get("nested_zoom", False),
                       "photo_card": tpl.get("photo_card", False),
                       "beat_sync": tpl.get("beat_sync", False)},
        },
        is_public=True,
        created_by=None,
    )
    if existing is not None:
        # Catalog recipes evolve (e.g. nested-zoom slots); refresh the
        # seeded row so old DBs pick up the fix instead of serving the
        # stale slot recipe forever.
        if (existing.media_slots != row.media_slots
                or existing.global_effects != row.global_effects):
            existing.media_slots = row.media_slots
            existing.global_effects = row.global_effects
            existing.beatmap = row.beatmap
            existing.description = row.description
            await db.commit()
            await db.refresh(existing)
        return existing
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row
