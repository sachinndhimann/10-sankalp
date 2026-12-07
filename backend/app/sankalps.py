"""The ten sankalps. Ids are stable; wording lives in the frontend for both languages."""
SANKALPS = [
    {"id": "s1", "en": "Keep a daily diary", "hi": "डायरी लिखने की आदत डालें"},
    {"id": "s2", "en": "Write down expenses every day", "hi": "मासिक खर्चा प्रतिदिन लिखें"},
    {"id": "s3", "en": "Travel to free the mind", "hi": "मुक्ति के लिए यात्रा जरूर करें"},
    {"id": "s4", "en": "Read a few pages of wisdom literature", "hi": "किसी ग्रंथ के कुछ पन्ने जरूर पढ़ें", "unit": "pages"},
    {"id": "s5", "en": "Add or cut one food each month", "hi": "खाने में प्रत्येक माह कुछ ऐड/कम करें"},
    {"id": "s6", "en": "Learn about the world", "hi": "दुनिया के बारे में ज्ञान अर्जित करें"},
    {"id": "s7", "en": "Master a physical sport", "hi": "शारीरिक खेल में विशेष योग्यता हासिल करें", "unit": "min"},
    {"id": "s8", "en": "Develop a special art", "hi": "किसी विशेष कला को विकसित करें", "unit": "min"},
    {"id": "s9", "en": "Care for nature and living beings", "hi": "पर्यावरण और जीवों के प्रति जागरूकता"},
    {"id": "s10", "en": "Help needy children grow", "hi": "जरूरतमंद बच्चों के विकास में योगदान दें"},
]
SANKALP_IDS = [s["id"] for s in SANKALPS]
EXPENSE_CATEGORIES = ["Food", "Travel", "Home", "Health", "Learning", "Giving", "Other"]
