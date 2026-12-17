"""Fixed, well-written answers for the questions every contact asks. These never touch the model, so the wording
is always correct, in the person's language (English or Hinglish), and cannot be derailed or hallucinated."""
import random
import re

_HI_WORDS = set(
    "hai hain hu hoon kya kyun kyu kaise kaisa kaisi kab kaha kahan kidhar kaun kon kitna kitne nahi nahin haan han ji acha accha theek thik bhai yaar tu tum aap mera meri mere tera teri tere uska uski woh wo ye yeh abhi aaj kal bata batao bol bolo karo kar karna sakta sakte sakti chahiye chal chalo mujhe tujhe humein hume apna apni apne bhej dena mein toh aur lekin kuch koi sab bahut thoda sirf jaldi paji ek suna sunade sunao batana samajh samjha gaya raha rahi rha kr krna hun kaam dekh tak wala wali".split())


def lang(text):
    t = (text or "").lower()
    if re.search(r"[ऀ-ॿ]", t):
        return "hi"
    words = re.findall(r"[a-z']+", t)
    if not words:
        return "en"
    hits = sum(1 for w in words if w in _HI_WORDS)
    return "hi" if hits >= 2 or hits / len(words) >= 0.3 else "en"


def _n(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\sऀ-ॿ']", " ", (text or "").lower())).strip()


PATTERNS = [
    ("ack", r"^(ok+|okay|k+|kk|hmm+|fine|theek hai|thik hai|acha|accha|cool|done|got it|noted|sure|alright|\U0001F44D)$"),
    ("thanks", r"^(thanks?|thank you|thx|thank u|ok thanks?|shukriya|dhanyavad|thanks a lot)( .*)?$"),
    ("bye", r"^(bye+|goodbye|good ?night|tata|ok bye|alvida|see you|cya|gn)( .*)?$"),
    ("how_are_you", r"(how are you|how r u|how are u|kaise ho|kaisa hai|kaisi ho|kya haal|haal chaal|kya chal raha|wassup|whats up)"),
    ("greeting", r"^(hi+|hello+|hey+|hii+|hlo|helo|namaste|namaskar|good (morning|afternoon|evening)|gm|sup|yo|hola|salaam|ram ram)( .*)?$"),
    ("pleasantry", r"\b(nice|lovely|good|great|glad|pleased|happy|pleasure)\b.{0,12}\b(meet|meeting|met|talking|chatting|speaking|connecting)\b|\b(nice|good|great|lovely) (to )?(see|hear|talk) (you|u)\b"),
    ("compliment", r"^(good|nice|great|awesome|cool|amazing|well done|nice work|great job|superb|badiya|bahut badiya|mast|zabardast)( (bot|job|work|one|going))?$"),
    ("identity", r"\b(who are you|who r u|who is this|what are you\b|tell me about yourself|about yourself|introduce yourself|"
                 r"your intro|apna intro|intro (do|de|bata|dena)|give me your intro|tu (kon|kaun)|tum (kon|kaun)|aap (kon|kaun)|"
                 r"kaun ho|kon ho|kaun hai tu|kon hai tu|tum kya ho|tu kya hai|who made you|kisne banaya)"),
    ("capabilities", r"(what can you (do|answer|help|tell)|what do you do|what all can you|your (functionalit|feature|capabilit)|functionalit|capabilit|features|"
                     r"how can you help|kya kya kar|kya kar (sakta|sakte|sakti|leta)|kya kaam|apni functionalit|help me|"
                     r"what all can you|tum kya kar|tu kya kar)"),
    ("joke", r"\b(joke|jokes|chutkula|chutkule)\b"),
    ("where_owner", r"\b(himanshu|sir|bhaiya|woh|wo|he)\b.{0,30}\b(kaha|kahan|kidhar|where|busy|free|available|kab|when|doing|"
                    r"kya kar raha|kya kr raha|office|ghar|reply|aayega|milega)"
                    r"|(where|kaha|kahan|kidhar) .{0,12}(himanshu|sir)|(himanshu|sir) (kaha|kahan)"
                    r"|what (is )?he (is )?doing|currently he"),
]
_QUESTION = re.compile(r"\b(time|when|kab|can|could|will|would|where|how|what|why|which|kya|kaise|kaun|kyun)\b")
_COMPILED = [(name, re.compile(rx)) for name, rx in PATTERNS]


def detect(text):
    t = _n(text)
    if not t:
        return None
    for name, rx in _COMPILED:
        if rx.search(t):
            # greeting/ack/thanks/bye must be the whole message, others may be part of it
            if name in ("pleasantry", "compliment") and (len(t.split()) > 9 or _QUESTION.search(t) or "?" in (text or "")):
                continue  # "what is a good time to meet him" is a question, not small talk
            if name in ("ack", "thanks", "bye", "greeting") and len(t.split()) > 4:
                continue  # "thanks, and where is the office?" is a question, not just thanks
            return name
    return None


JOKES = {
    "en": ["Why don't scientists trust atoms? Because they make up everything! \U0001F604",
           "Why did the phone wear glasses? Because it lost its contacts! \U0001F604",
           "I told my computer I needed a break, and now it keeps showing me vacation ads. \U0001F605"],
    "hi": ["Teacher: Tum late kyun aaye? Student: Sir, board pe likha tha 'School ahead, go slow'! \U0001F604",
           "Pappu ne WiFi ka password poocha. Dost: 'Pehle chai pila.' Pappu: 'Ab toh connection hi strong hai!' \U0001F605",
           "Mobile ne kaha: 'Itna mat dekho mujhe, battery low ho jaati hai.' \U0001F604"],
}

T = {
    "greeting": {
        "en": "Hello! \U0001F60A I'm {bot}, {owner}'s AI assistant. How can I help you?",
        "hi": "Namaste! \U0001F60A Main {bot} hoon, {owner} ka AI assistant. Bataiye, main aapki kya madad kar sakta hoon?"},
    "identity": {
        "en": "I'm {bot}, an AI assistant made by {owner} to reply on his behalf while he's unavailable. "
              "I can answer common questions, take a message for him, and let him know you reached out.",
        "hi": "Main {bot} hoon, {owner} ka banaya hua AI assistant. Jab woh available nahi hote, tab main unki taraf se jawab deta hoon. "
              "Main aam sawaalon ke jawab de sakta hoon aur aapka message unhe pahuncha sakta hoon."},
    "capabilities": {
        "en": "Here's what I can do:\n• Answer common questions about {owner}\n• Take a message and let him know you reached out\n"
              "• Tell you when he's available\n\nI can't make decisions, share personal details or handle payments on his behalf.",
        "hi": "Main yeh kar sakta hoon:\n• {owner} ke baare mein aam sawaalon ke jawab dena\n• Aapka message unhe pahunchana\n"
              "• Unki availability batana\n\nMain unki taraf se faisle, personal details ya payment handle nahi kar sakta."},
    "how_are_you": {
        "en": "I'm doing well, thank you! \U0001F60A How can I help you today?",
        "hi": "Main bilkul theek hoon, shukriya! \U0001F60A Bataiye, kya madad kar sakta hoon?"},
    "pleasantry": {"en": "It's lovely to meet you too! \U0001F60A How can I help you?",
                   "hi": "Aapse milkar bahut accha laga! \U0001F60A Bataiye, main kya madad kar sakta hoon?"},
    "compliment": {"en": "Thank you, that's kind of you! \U0001F60A", "hi": "Shukriya, aapka bahut dhanyavad! \U0001F60A"},
    "thanks": {"en": "You're welcome! \U0001F60A", "hi": "Koi baat nahi! \U0001F60A"},
    "bye": {"en": "Goodbye! \U0001F44B Take care.", "hi": "Theek hai, phir milte hain! \U0001F44B Apna dhyan rakhiye."},
    "where_owner": {
        "en": "{status}I've let {owner} know you asked. Is there a message you'd like me to pass on?",
        "hi": "{status}Maine {owner} ko bata diya hai ki aapne poocha tha. Kya koi message dena hai?"},
}
DEFAULT_STATUS = {
    "en": "{owner} isn't available right now, and I don't have details about where he is or what he's doing. ",
    "hi": "{owner} abhi available nahi hain, aur mere paas unki location ya kaam ki jaankari nahi hai. "}


def answer(intent, language, cfg, kb):
    """Text for a fixed intent, or None (also None for 'ack': a bare 'ok' needs no reply)."""
    if intent == "ack":
        return None
    if intent == "joke":
        return random.choice(JOKES[language])
    sub = {"bot": cfg.bot_name, "owner": cfg.owner_name}
    if intent == "capabilities" and kb.get("capabilities"):
        return kb["capabilities"]
    if intent == "identity":
        text = T["identity"][language].format(**sub)
        if language == "en" and kb.get("about"):
            text += f" About {cfg.owner_name}: {kb['about']}"
        return text
    if intent == "where_owner":
        status = (kb.get("status") or "").strip()
        if status and lang(status) != language:
            status = ""  # a status written in the other language would mix languages in one reply
        status = status + " " if status else DEFAULT_STATUS[language].format(**sub)
        return T["where_owner"][language].format(status=status, **sub)
    if intent in T:
        return T[intent][language].format(**sub)
    return None
