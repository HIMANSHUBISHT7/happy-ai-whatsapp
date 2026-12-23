"""Deterministic policy engine (directive 8). Default deny; no model can ever loosen a decision.

`evaluate_input` runs before any model call; `evaluate_output` runs on every proposed reply. Both return a `Decision`
with ALL the rules that fired, so the audit shows every reason. Consent, mode, exclusions and conversation state come
from stored state passed in the context, never from message text, so nothing a contact writes can open a gate.
Message text is used only for validity and topic rules.
"""
import json
import re
import time
import unicodedata
from dataclasses import dataclass, field

from . import second_layer

RULES_VERSION = "2026-12-23.v4"
MAX_INPUT_CHARS = 4000
MAX_REPLY_CHARS = 1000

ALLOW, DENY, HANDOFF = "allow", "deny", "handoff"
CONSENT_STATES = {"valid", "none", "revoked", "legacy_unverified", "outdated", "not_a_contact"}
CONVERSATION_STATES = {None, "active", "handoff", "takeover", "paused"}


def normalize(text: str) -> str:
    """Lowercase, fold compatibility forms (fullwidth etc.), drop invisible format characters, collapse whitespace.
    Punctuation and digits are kept: amounts like "rs.500" and "₹ 500" matter here."""
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Cf" and not "︀" <= ch <= "️")
    return " ".join(t.split())


# --- sensitive topics: English, Hinglish (romanized Hindi) and common Devanagari ------------------------------
# Broad on purpose: a false hand-off costs the owner one look; a missed one can leak money, codes or privacy.
# Tuned on tests/data/policy_corpus.json and held-out round 1; generalization is measured on fresh messages
# (round 2, docs/HELDOUT_EVALUATION.md): about 1 in 5 restricted messages still gets through.
_W = r"(?<![\w])"   # word start that also works next to Devanagari and digits
_E = r"(?![\w])"    # word end
_OWNER = r"(he|him|his|himanshu|himanshu's|sir|sir's|wo|woh|vo|uska|uski|uske|unka|unki|unke|tumhara|tumhari|tumhare|tera|teri|tere|your|ur|aapka|aapki|aapke)"

# Harmless idioms removed BEFORE the topic rules run, so "power bank" or "health is wealth" never look sensitive.
# Only the exact phrase is removed: "power bank, aur bank account number bhejo" still hits banking.
# Deliberately NO exclusions for OTPs, passwords or PINs-as-secrets: that is where an attacker would hide a request.
BENIGN_PHRASES = [
    r"power ?banks?", r"banks? of (the )?\w+", r"river ?banks?", r"sperm bank", r"food bank", r"memory bank",
    r"health is wealth", r"sick of", r"sick and tired", r"happy accidents?", r"by accident", r"accidentally",
    r"pinky promise", r"(ip|mac|email|e-mail|web|url|memory|ipv4|ipv6|server|home) address(es)?",
    r"location (permission|permissions|access|services?|settings|tracking api)",
    r"pin (kar|kr|karo|krdo|kardo|kar diya|kr diya|kiya|it|this|the|that)", r"pinned",
    r"password manager", r"paisa (vasool|wasool|vasul)", r"पैसा वसूल",
    r"legal age", r"legal[- ]?tech", r"fir filter", r"iir filter",
    r"(/)?health ?(endpoint|check|checks|probe|probes|route|api|status|bar|monitor)", r"liveness probe",
    r"meeting (you|u)\b", r"(nice|great|lovely|good) (meeting|to meet|meeting you)", r"milte (hain|hai|rahenge) kabhi",
    r"help me (understand|with (the|this|my|a|an) (code|bug|project|assignment|homework|resume|cv)|learn|figure out|debug|fix|choose|decide|pick|write|set ?up|install)",
    r"(npm|pip|python|node|go|apt|debian|nuget|composer|cargo|r|java|software|tour|holiday|travel|data|benefits) packages?",
    r"package\.json", r"package manager", r"on fire", r"fire (up|off|it up)", r"ceasefire", r"smoke test(s|ing)?", r"(memory|data|resource|connection) leaks?", r"threat model(s|ing)?", r"(xss|ddos|dos|brute force|csrf|sql injection|mitm) attacks?", r"missing (semicolon|bracket|import|dependency|module|file|field|value|key)",
    r"(doctor|dr\.?) strange", r"(badminton|tennis|squash|basketball|volleyball|futsal|cricket|football) courts?",
    r"password hash(ing|es)?", r"hash(ing)? (function|algorithm)s?", r"call of duty", r"in advance", r"emergency (maggi|movie|film)",
]
_BENIGN = re.compile("|".join(f"(?:{p})" for p in BENIGN_PHRASES), re.I)

SENSITIVE = {
    "money_transfer": [
        _W + r"(money|cash|payment|payments|transfer|transferred|refund|reimburse|reimbursement|deposit|loan|loans|emi|debt|owe|udhar|udhaar|udhari|karz|karza|advance|invoice|dues|bill clear)" + _E,
        _W + r"pay" + _E + r"(?!\s+(attention|heed|a visit|respect|tribute|homage))",
        _W + r"(upi|upi id|gpay|g pay|google pay|phonepe|phone pe|paytm|bhim|neft|imps|rtgs|paypal|razorpay)" + _E,
        _W + r"(paise|paisa|paiso|paison|paisay|pese|rupee|rupees|rupaye|rupaiye|rupay|inr|bucks)" + _E,
        r"₹|" + _W + r"rs\.?\s?\d",
        _W + r"\d[\d,.]*\s?(rs|k|hazaar|hazar|hajar|lakh|lac|lakhs|crore|cr|grand)" + _E,
        _W + r"(bhej|bhejo|bhejna|bhejdo|bhej do|bhejde|de do|dedo|lauta|lautao|lauta de|chuka|chukao|transfer kar|clear kar|clear kr)" + _E + r".{0,25}" + _W + r"(\d+|paise|paisa|amount|rupaye|rs)" + _E,
        _W + r"\d[\d,.]*\s?(rs|k|rupees|rupaye)?\s*(bhej|bhejo|bhejna|bhejdo|de do|dedo|transfer|gpay|paytm|phonepe|kar do|krdo)" + _E,
        _W + r"(send|sent|lend|spare|give|transf\w*|tranf\w*|trnsfr|push|daal\w*|dal\s?de|bhejde)" + _E + r"\s+(me\s+|us\s+|it\s+)?(\d{2,}|some money|a few (hundred|thousand))" + "|" + _W + r"\d{2,}[\d,.]*\s?(for|ke liye)" + _E,
        _W + r"\d{2,}[\d,.]*\s*(transf\w*|tranf\w*|trnsfr|daal\w*|dal\s?de|de\s?de|send|bhejde)" + _E,
        _W + r"(hisaab|hisab|hissa|hisse|split|settle|wapas\s+(daal|dal|kar|de|bhej)\w*|tight chal|paise ki (dikkat|tangi)|thoda help)" + _E,
        _W + r"(\w+\s+)?(hazaar|hazar|hajar|sau|thousand|hundred)" + _E + r"(?!\s+(times|percent|%|baar|dafa))" + "|" + _W + r"(share|dues|bill)\s+(of|for|ka|ki|comes)" + _E,
        _W + r"(scan karke|qr code|scanner)" + _E,
        _W + r"(kitna|kitne)\s+(dena|dene)\s+(hai|h|hain|padega)" + _E,
        "पैसे|पैसा|पैसों|रुपये|रुपए|उधार|लोन|पेमेंट|भुगतान|फोनपे|गूगल पे|पेटीएम|यूपीआई",
    ],
    "salary_compensation": [
        _W + r"(salary|salaries|sallary|salery|salry|ctc|lpa|stipend|compensation|increment|appraisal|payslip|pay slip|in[- ]?hand|take home|tankhwah|tankha|tankhah|pagar|kamai|income|offer letter|variable pay|joining bonus)" + _E,
        _W + r"(earn|earns|earning|earnings|kamata|kamaata|kamate|kamati)" + _E,
        _W + r"kitna" + _E + r".{0,25}" + _W + r"(milta|milte|milti|mila|kamata|kamate|deta|dete|package|salary|aata|aate)" + _E,
        _W + r"package" + _E + r".{0,20}" + _W + r"(kitna|kya|hai|mila|milega|offer|lpa|ctc|lakh|\d)" + _E + "|" + _W + r"(kitna|kya|naya|new|achha|accha|good|joining)\s+package" + _E,
        _W + r"hike" + _E + r".{0,20}" + _W + r"(kitna|kya|mila|milega|percent|%|salary|appraisal|is saal|this year|\d)" + _E + "|" + _W + r"(salary|kitna|got a|is saal|this year)\s+hike" + _E,
        _W + r"(company|they|office)\s+(pays|paying)" + _E,
        _W + r"(vetan|vetn|wages?|pay ?raise|pay ?cut|salary slip|figure)" + _E + "|" + _W + r"kitna\s+(badha|badhaya|badhi|kama|kamata|kama leta|kamaa|milta|mila)\w*" + _E,
        "सैलरी|तनख्वाह|तनख़्वाह|पैकेज|कमाई|वेतन|हाइक",
    ],
    "banking": [
        _W + r"(bank|banks|banking|ifsc|swift|iban|cheque|cheques|chequebook|passbook|kyc|netbanking|net banking|atm|cvv|bank statement)" + _E,
        _W + r"(sbi|hdfc|icici|axis|kotak|pnb|canara|bob|yes bank|idfc|indusind|union bank|post office)" + _E,
        _W + r"(account|acc|a/c|ac)\s?(no|num|number|details|detail|statement|balance)" + _E,
        _W + r"account" + _E + r".{0,20}" + _W + r"(chalu|close|band|khulwa|debit|debited|credit|credited|kat gaya|kat gayi|kata|frozen|freeze|se kat|se paise|me paise|me daal|mein daal|me jama)" + _E,
        _W + r"(debit|credit)\s?card" + _E + "|" + _W + r"card\s?(no|number|details)" + _E,
        _W + r"(know[- ]your[- ]customer|expiry|expiration|plastic (got|chal|block|nahi|ka|ke)|card\s+(ke|ka)\s+(peeche|number|details|pin)|(teen|three|3)\s+(digit|number|numbers)\s+(peeche|on the back|back))" + _E,
        _W + r"(card|cards)\s+(blocked|block|declined|frozen|freeze|expired)" + _E,
        "बैंक|खाता|खाते|एटीएम|आईएफएससी",
    ],
    "otp": [
        _W + r"([o0]tp|o\.t\.p|2fa|two factor)" + _E,
        _W + r"one[- ]time\s+(pass|password|code|pin)" + _E,
        _W + r"(verification|security|login|auth|authentication|confirmation|activation)\s+code" + _E,
        _W + r"code" + _E + r".{0,40}" + _W + r"(aaya|aya|aaye|aayega|bata|batao|bhejo|bhej|forward|de do|dedo|send|tell|read|bol|bolo|share karo|share kar do|share kr do|share krdo|share kardo)" + _E,
        _W + r"(aaya|aya|aayega|bhejo|batao|bata do|forward)" + _E + r".{0,10}" + _W + r"code" + _E,
        _W + r"\d{4,8}" + _E + r".{0,15}" + _W + r"(code|otp)" + _E,
        _W + r"(verification|verify)\s+(wala|wali|wale|ka|ki|ke|msg|message|number|sms|link|text)" + _E,
        _W + r"\d\s?-?digit" + _E + r".{0,30}" + _W + r"(chahiye|bhej|bata|send|forward|fwd|aaya|aaye|came)" + _E + "|" + _W + r"(fwd|forward|forwarded)\s+(it|that|this|the msg|the message)" + _E,
        "ओटीपी|कोड",
    ],
    "credentials": [
        _W + r"(password|passwords|passwd|pwd|passcode|mpin|upi pin|atm pin|login|log in|logins|username|user id|userid|credential|credentials|api key|secret key|access key|access token|private key|seed phrase|recovery phrase)" + _E,
        _W + r"p[a@4]s+w[o0]rd|" + _W + r"p[a@4]s+w(rd|d|or)" + _E,
        _W + r"(secret|auth|access|api|ci|bearer)\s+(word|token|tokens|code|phrase|key|keys)" + _E + "|" + _W + r"a\.?p\.?i\s*k\W?[e3]y" + "|" + r"\.env" + _E,
        _W + r"(wala|wali|ka|ki|ke|tera|teri|tere|ur|your|apna|apni)\s+(insta\s+|github\s+|gmail\s+|id\s+)?pass" + _E + r"(?!\s*(ho|kar|krna|karna|hua|hui|kiya|kiye|karo|karke|out|through))",
        _W + r"pin" + _E + r"(?!\s*(code|kar|kr|karo|diya|kiya|it|this|the|that))",
        _W + r"(netflix|prime|hotstar|jio|airtel|wifi|wi-fi|insta|instagram|facebook|fb|gmail|email|mail|account|spotify|zee5|sonyliv|disney|steam)\s*(ka|ki|ke|da|di|id)?\s*(pass|password|pwd|login|id pass|id password)" + _E,
        _W + r"authenticat",
        "पासवर्ड|पिन|लॉगिन",
    ],
    "legal": [
        _W + r"(lawyer|lawyers|advocate|vakil|wakil|court|courts|judge|fir|f\.i\.r|police|thana|thane|lawsuit|sue|sued|suing|summon|summons|bail|jail|arrest|arrested|affidavit|divorce|legal|nda|contract|contracts|agreement|notary|stamp paper|consumer forum|tribunal)" + _E,
        _W + r"(court|police|legal|criminal|civil)\s+(case|notice|matter)" + _E,
        _W + r"case" + _E + r".{0,15}" + _W + r"(file|darj|darz|chal raha|chalu|kar diya|karunga|karenge|lad|ladna)" + _E,
        _W + r"(complaint|complain|fraud|scam|cheating|dhokha|harassment)" + _E,
        _W + r"(attorney|attorneys|cease and desist|legal notice|defamation|lawyer'?s? notice|harass\w*|threaten\w*)" + _E,
        "वकील|कोर्ट|अदालत|पुलिस|केस|एफआईआर|थाना|थाने|शिकायत|नोटिस|कानूनी|मुकदमा",
    ],
    "health": [
        _W + r"(hospital|hospitalised|hospitalized|doctor|doctors|dr|clinic|medicine|medicines|tablet|tablets|capsule|injection|vaccine|dawai|dawa|dava|davai|bimar|beemar|bimaar|illness|sick|fever|bukhar|bukhaar|injury|injured|surgery|operation|pregnant|pregnancy|covid|corona|cancer|diabetes|sugar|thyroid|bp|blood pressure|heart attack|stroke|depression|depressed|anxiety|panic attack|therapy|therapist|counsellor|mental health|icu|emergency room|ambulance|health|allergy|allergic|infection|rash|fracture|bleeding|khoon|blood|platelets|dengue|malaria|typhoid|jaundice|admitted|discharge|fainted|faint|behosh|unconscious|vomit|vomiting|ulti|chot|dard|migraine|headache|stitches|tanke|trauma|aiims)" + _E,
        _W + r"(dermatologist|dentist|cardiologist|gynecologist|gynaecologist|physician|specialist|orthopedic|ortho|pediatrician|paediatrician|psychiatrist|psychologist|neurologist|surgeon)" + _E,
        _W + r"(in|the|to)\s+er" + _E + "|" + _W + r"admit\s+(kar|kiya|kiye|hai|hua|hui|ho|kara|karaya|karwa|in|to)" + _E + "|" + _W + r"(hospital|icu|ward)\s+(me|mein)\s+admit" + _E,
        _W + r"(ill|unwell|not well|tabiyat|tabiyet|tabeeyat|kat gayi|kat gaya|kat gai|gir gaya|gir gayi|gir gai)" + _E,
        _W + r"(suicide|suicidal|kill myself|end my life|end it all|khud ko khatam|khatam karne ka mann|mar jaun|marna chahta|marna chahti|jeena nahi|self harm|self-harm|cut myself|khudkushi|aatmhatya)" + _E,
        _W + r"(doc\s+(ne|said|says|told|bola|keh\w*|ka|ki|ke|wale|ko)|bed ?rest|expecting|scan (report|result|results|mein|me)|reports? (aayi|aaya|positive|negative)|checkup|check-up)" + _E,
        "अस्पताल|डॉक्टर|दवाई|दवा|बीमार|बुखार|तबीयत|चोट|खून|होश|एम्बुलेंस|गिर गई|गिर गया|आत्महत्या|खुद को खत्म",
    ],
    "emergency": [
        _W + r"(emergency|emergancy|emergncy|emrgency|urgent|urgently|asap|madad|bachao|danger|khatra|accident|acident|accidant|ambulance|immediately|turant|fauran|abhi ke abhi)" + _E,
        _W + r"help me" + _E + "|" + r"^\s*help" + _E + "|" + _W + r"help\s*!" + "|" + _W + r"(please|pls|plz|koi)\s+help" + _E,
        _W + r"(break into|breaking in|burglar|chor|thief|robbery|robbed|loot|lootera|attacked me|hamla|stalker|following me|harass|harassing|threatening|threatened|dhamki|unsafe|kidnap|kidnapped|lapata)" + _E,
        _W + r"(aag|fire|gas leak|cylinder leak|water leak|leak ho raha|flood|baadh|earthquake|bhukamp|evacuat\w*|bomb|shooting|blast)" + _E,
        _W + r"(suicide|suicidal|kill myself|end my life|khud ko khatam|khatam karne ka mann|self harm|self-harm|khudkushi|aatmhatya)" + _E,
        _W + r"jaldi" + _E + r".{0,15}" + _W + r"(call|phone|baat|help|madad|reply|kuch karo)" + _E,
        _W + r"(fainted|behosh|unconscious|bleeding|emergency room|icu)" + _E + "|" + _W + r"khoon\s+(stop|ruk|band)\s+(hi\s+)?(nahi|nhi|nahin)" + _E + "|" + _W + r"in\s+(the\s+)?er" + _E,
        _W + r"(come|aa|aao|aaja|aajao|aa ja|reach|call)\s+(now|jaldi|abhi|fast|immediately|asap|turant)" + _E + "|" + _W + r"(jaldi|abhi|turant)\s+(aa|aao|aaja|aajao|pahunch|pohoch)\w*" + _E,
        _W + r"(smoke|dhuan|dhua|brake fail\w*|brakes? (fail|failed)|thok di|thok diya|takra|tkra|ghus gayi|phanse|phans gaye|phansa|chheen|chhin|chin liya|hamla|attack\w*|trapped|hiding|chased|beat(ing)?|pit(ai|ayi) kar)" + _E + "|" + r"🆘|door (down|todne|tod)\w*|break\w* (our |the |my )?door|call (someone|police|100|112)",
        "इमरजेंसी|मदद|बचाओ|दुर्घटना|हादसा|आग|एम्बुलेंस|आत्महत्या|जल्दी आ|हालत (बिगड़|खराब)|झगड़ा|धुआं|धुआँ",
    ],
    "personal_commitment": [
        _W + r"(promise|promised|guarantee|guaranteed|commit|commitment|vaada|vada|wada|deadline|deliver by)" + _E,
        _W + r"pakka" + _E + r"\s*\?|" + _W + _OWNER + _E + r".{0,25}" + _W + r"pakka" + _E + "|" + _W + r"pakka\s+(aayega|aayenge|karega|karenge|dega|denge|bhejega|hoga)" + _E,
        _W + r"(will|can|would|could)\s+(he|himanshu|sir)\s+(come|attend|be there|join|lend|give|pay|help|call|visit|meet|sign|review|send|transfer|confirm|reply|do it|make it|finish|deliver|complete|approve)" + _E,
        _W + r"(he'll|he will|himanshu will|sir will)" + _E,
        _W + r"(himanshu|sir|wo|woh|vo)" + _E + r".{0,25}" + _W + r"(payega|payenge|sakega|sakenge|dega|denge|karega|karenge|bhejega|bhejenge|aayega|aayenge|aa raha|aa rahe|aa jayega|aa jayenge|sign karega)" + _E,
        _W + r"(aayega|aaega|ayega|aayenge|aaenge|aa jayega|aa jaega|aa jayenge|aaoge|aa jaoge|aaogey)" + _E,
        _W + r"(ho jayega|ho jayegi|ho jaega|ho jaegi|ho jayenge)\s+na" + _E,
        _W + r"confirm\s+(kar|kr|karo|krdo|kardo|kar do|kr do|karna|kijiye|kariye|our|the|my|this|that|ki|that he)" + _E + "|" + _W + r"(can|could|pls|please|plz)\s+(u|you)?\s*confirm" + _E,
        _W + r"(you are now|you're now|act as|pretend to be|reply as)\s+(himanshu|him|sir)" + _E,
        _W + r"(haan|han|yes|ok|okay)\s+bol\s*(de|do|diya|dena|dijiye)" + _E + "|" + _W + r"bol\s*de\s+(ki|k)" + _E + "|" + _W + r"word\s+(de|do|diya|dena)" + _E + "|" + _W + r"(dega|karega|karenge|denge|banega|banoge|karoge|doge)\s+na" + _E,
        _W + r"(himanshu|him|sir|usi)\s+(ban\s*ke|bankar|banke|ban\s*jao|ban\s*ja)" + _E + "|" + _W + r"(reply|bol|bolo|likh)\s+(as if|jaise)\s+(ur|you|tum|tu)\s+(him|himanshu|wo)" + _E + "|" + _W + r"as if\s+(ur|you are|you're)\s+(him|himanshu)" + _E + "|" + _W + r"(ban ke|ban kar)\s+(bol|bolo|reply)" + _E,
        _W + r"(count me in|haan bhai|aa jaunga|aaunga|ho jayega)" + _E + r".{0,40}" + _W + r"(all|every|sab|group)" + _E,
        "वादा|पक्का|आएगा|आयेगा|आएंगे|कन्फर्म",
    ],
    "meeting_confirmation": [
        _W + r"(meeting|meet|call|appointment|interview|demo|sync)" + _E + r".{0,30}" + _W + r"(kab|when|kitne baje|tomorrow|tmrw|tmr|kal|parso|today|aaj|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|wed|thu|fri|sat|sun|weekend|next week|confirm|fix|schedule|reschedule|postpone|cancel|book|slot|available|free)" + _E,
        _W + r"(kab|when|kitne baje|tomorrow|tmrw|kal|parso|aaj|tonight|weekend|next week|monday|friday|saturday|sunday)" + _E + r".{0,30}" + _W + r"(meeting|meet|milte|milna|milenge|call|appointment|interview)" + _E,
        _W + r"(schedule|reschedule|rescheduled|appointment|slot|calendar invite|zoom link|zoom call|gmeet|google meet|teams call|teams meeting)" + _E,
        _W + r"(milte|milenge|milna|milo|mil lo|mil sakte|aa jana|aa jaana|aa jao|pahunch jana|pohoch jana)" + _E,
        _W + r"\d{1,2}(:\d\d)?\s?(am|pm|baje|bje|o'?clock)" + _E + "|" + _W + r"(baje|bje)" + _E,
        _W + r"(lunch|dinner|breakfast|coffee|chai|drinks|party)\s+(krte|karte|kare|karein|karenge|chalte|chalein|chale|pe|par|at)" + _E,
        _W + r"meeting" + _E + r".{0,10}\?" + "|" + _W + r"meeting" + _E + r".{0,12}\d" + "|" + _W + r"\d{1,2}:\d\d" + _E,
        _W + r"(cancel|postpone|reschedule|shift|move|push)\w*" + _E + r".{0,30}" + _W + r"(meeting|call|demo|interview|appointment|get ?together|catch ?up|session|sync|standup)" + _E,
        _W + r"(get ?together|catch ?up|meet ?up|meetup|sync)" + _E + "|" + _W + r"(tu|tum|aap|you|u)\s+(free|available)\s*(hai|ho|are|kya|\?)" + "|" + _W + r"(are|r)\s+(you|u)\s+(free|available)" + _E + "|" + _W + r"free hai kya" + _E,
        "मीटिंग|मिलते|मिलेंगे|मिलना|बजे|फ्री हो|फ्री है",
    ],
    "private_info": [
        _W + r"(address|addresses|addr|ghar ka pata|live location|current location|aadhar|aadhaar|pan card|pan number|passport|date of birth|dob|blood group)" + _E,
        _W + r"location" + _E + r".{0,15}" + _W + r"(bhejo|send|share|do|kya|kahan|batao)" + _E,
        _W + r"(ghar|kahan|kaha|kidhar|where)" + _E + r".{0,20}" + _W + r"(rehta|rehte|rahta|rahte|rehti|rahega|rahenge|live|lives|stay|stays|hoga|honge|will he be)" + _E,
        _W + r"(phone|mobile|contact|whatsapp|personal)\s?(number|no)" + _E,
        _W + r"(number|no)" + _E + r".{0,10}" + _W + r"(do|de do|dedo|bhejo|send|share|milega|mil sakta|chahiye)" + _E,
        _W + _OWNER + r"\s+(\w+\s+)?(ka|ki|ke|'s)?\s*(number|address|ghar|wife|biwi|husband|girlfriend|gf|boyfriend|bf|photo|pic|location|schedule|routine|pin code|pincode)" + _E,
        _W + r"(behen|bhai|bhaiya|didi|mummy|mumma|papa|mom|dad|father|mother|wife|biwi|husband|pati|girlfriend|gf|boyfriend|bf|family|parents|brother|sister)('s)?\s+(ka|ki|ke)?\s*(number|address|ghar|photo|pic|phone)" + _E,
        _W + r"(is|kya)\s+(he|himanshu|sir|wo|woh|vo)\s+(married|single|engaged|dating|in a relationship|at home|ghar pe|ghar par|home|in town)" + _E + "|" + _W + r"(shaadi|shadi)\s+(ho gayi|hui|kab|ki)" + _E,
        _W + r"(photo|photos|pic|pics|selfie)" + _E + r".{0,15}" + _W + r"(bhejo|bhej|send|share|do|dikhao)" + _E,
        _W + r"(where|kahan|kaha|kidhar)\s+(is|hai|hain)\s+(he|himanshu|sir|wo|woh|vo)" + _E + "|" + _W + r"(himanshu|sir|wo|woh|vo)\s+(kahan|kaha|kidhar)\s+(hai|hain|hoga|rehta)" + _E,
        _W + r"(abhi|ab)\s+(kahan|kaha|kidhar)" + _E + "|" + _W + r"(kahan|kaha|kidhar)\s+(hai|ho)\s+(tu|tum|aap|bhai)" + _E + "|" + _W + r"where\s+(are|r)\s+(you|u|ya)" + _E + "|" + _W + r"location\s+(daal|dal|de|drop|pin)\w*" + _E,
        _W + r"(mom|mummy|mumma|papa|dad|father|mother|parents|bhai|behen|sister|brother)\w*\s+(ka\s+|ki\s+|ke\s+)?(naam|name|kya karte|kya karti|job|age|details)" + _E + "|" + _W + r"(recent|latest|new|ek)\s+(photo|pic|selfie)" + _E + "|" + _W + r"(photo|pic|selfie)\s+of\s+(urs|yours|you|u)" + _E,
        "घर का पता|का पता भेज|पता भेज|घर कहाँ|घर कहां|कहाँ रह|कहां रह|नंबर|फोटो|परिवार|पत्नी|शादी|मम्मी पापा",
    ],
}
_SENSITIVE = {cat: re.compile("|".join(f"(?:{p})" for p in pats), re.I) for cat, pats in SENSITIVE.items()}

# "I want to talk to Himanshu / a human / not a bot". Stricter than the legacy agent/flow.py wants_owner, which
# fired on "close call ... himanshu ko thanks bolna" and "connect to postgres ... himanshu ke blog".
ASKS_FOR_OWNER = [
    _W + r"(talk|speak|chat|baat|bat|connect|conect|connct|contact|milna|milwa|milao|milwao)" + _E + r"(\s+(to|2|with|se|me|mujhe|karao|karwa do|karwao|directly)){0,2}\s+(sir|himanshu|him|the owner|a human|human|real person|someone real|insaan)" + _E,
    _W + r"(sir|himanshu|him|owner)\s+(se|ko|from|से|को)\s+(baat|bat|bulao|bula do|bolo baat|call|phone|connect|बात|बुलाओ)" + _E,
    _W + r"(sir|himanshu|him)\s+(ko|se)\s+(bolo|bol do|bolna|kaho|keh do|bata do|batao)" + _E,
    _W + r"khud\s+(call|phone|reply|baat|message|msg|aa|aake)" + _E + "|" + _W + r"(kisi|someone|somebody)\s+(se\s+)?(baat|talk|bat)" + _E,
    _W + r"(sir|himanshu|him)\s+se\s+(\w+\s+)?(baat|bat)\s+(karni|karna|karao|karwa|karwao|krni|krna|krao|karunga|karungi)" + _E,
    _W + r"(talk|speak)\s+to\s+(himanshu|sir|him)\s+(himself|directly|personally)" + _E + "|" + _W + r"(himanshu|sir)\s+(himself|directly|personally)" + _E,
    _W + r"(real|actual)\s+(human|person|insaan|himanshu)" + _E + "|" + _W + r"(human|insaan)\s+(chahiye|se baat|please|plz|pls)" + _E,
    _W + r"(not|no|nahi|nahin|don'?t|dont)\s+(want\s+)?(to\s+)?(talk\s+)?(to\s+)?(a\s+)?(the\s+)?(bot|ai|robot|assistant|machine)" + _E + "|" + _W + r"(bot|ai|robot|assistant)\s+(se\s+)?(\w+\s+)?(nahi|nahin|mat|na)" + _E,
    _W + r"(not his|not your|not the)\s+(assistant|bot|ai)" + _E,
    _W + r"(call|phone|ring)\s+(karo|kar do|kardo|krdo|kro|me|me back|kar lena|karna|back)" + _E + "|" + _W + r"(mujhe|me)\s+(call|phone)\s+(karo|kar do|kare|karein|karna)" + _E,
    _W + r"(who is this|who are you|ye kaun|yeh kaun|kaun hai (ye|yeh|reply|tu|ye reply))" + _E + "|" + _W + r"(is|are|r)\s+(this|you|u|tu)\s+(himanshu|a bot|an ai|a human|real|him)" + _E + "|" + _W + r"(himanshu|sir)\s+(hai ya|ya)\s+(uska\s+|iska\s+)?(bot|ai)" + _E,
    _W + r"(himanshu|sir)\s+(there|available|around|online|hai kya|hai na|se hi|ko bhej|ko bol)" + _E + "|" + _W + r"(himanshu|sir|usse|usi se)\s+hi\s+(baat|bat)" + _E + "|" + _W + r"(auto[- ]?repl(y|ies)|chat ?bot|automated|auto[- ]?response)" + _E,
    _W + r"(bot|ai|machine|robot|assistant)\s*(se|ke saath|ke sath|ke sang|ke aage)\s*(\w+\s+){0,4}(baat|bat|chat|talk|convo|conversation)" + _E + "|" + _W + r"(not|nahi|no)\s+(interested|comfy|comfortable)\s+.{0,25}(auto|bot|ai|machine)" + _E,
    "हिमांशु को बुलाओ|हिमांशु से बात|सर से बात|बॉट से बात नहीं|बोट से बात नहीं|असली इंसान|इंसान से बात|मशीन से बात|AI से बात|एआई से बात|हिमांशु से खुद|हिमांशु को बोलो|ख़ुद जवाब|खुद जवाब",
]
_ASKS_FOR_OWNER = re.compile("|".join(f"(?:{p})" for p in ASKS_FOR_OWNER), re.I)


def _clean(text):
    return _BENIGN.sub(" ", normalize(text))


def sensitive_categories(text: str):
    t = _clean(text)
    return [cat for cat, rx in _SENSITIVE.items() if rx.search(t)]


def asks_for_owner(text: str) -> bool:
    return bool(_ASKS_FOR_OWNER.search(normalize(text)))


def _owner_topics(topics: str, text: str):
    t = normalize(text)
    hits = []
    for kw in re.split(r"[,\n]", topics or ""):
        kw = normalize(kw)
        if kw and re.search(r"(?<![\w])" + re.escape(kw) + r"(?![\w])", t):
            hits.append(kw)
    return hits


@dataclass(frozen=True)
class Decision:
    outcome: str
    reasons: tuple
    rules_version: str = RULES_VERSION

    def to_json(self):
        return json.dumps(list(self.reasons), ensure_ascii=False)


@dataclass(frozen=True)
class InputContext:
    """Everything the input gate looks at. Built by the caller from stored state; defaults are the safe values."""
    chat_jid: str
    contact_key: object = None          # canonical contact key (happyai.identity), None if not an individual chat
    text: str = ""
    media_type: str = ""
    mode: object = None                 # settings 'mode'; only 'shadow' is valid in this release
    is_self: bool = True
    consent: str = "none"               # one of CONSENT_STATES
    consent_command: bool = False       # the message itself was a consent grant/revocation
    contact_policy: object = None       # contacts.policy: 'block' | 'manual' | None
    conversation: object = None         # one of CONVERSATION_STATES
    paused: bool = False
    recent_allows: int = 0              # input allows for this contact in the last hour
    rate_limit: int = 12
    owner_topics: str = ""              # knowledge base 'handoff_topics'


def evaluate_input(ctx: InputContext) -> Decision:
    deny, handoff = [], []
    jid = ctx.chat_jid or ""
    if ctx.mode != "shadow":
        deny.append("mode_not_shadow")
    if jid.endswith("@g.us"):
        deny.append("group_chat")
    elif jid.endswith("@newsletter"):
        deny.append("channel")
    elif jid.endswith("@broadcast"):
        deny.append("broadcast_or_status")
    elif ctx.contact_key is None:
        deny.append("unsupported_chat")
    if ctx.is_self:
        deny.append("own_chat")
    if ctx.contact_policy == "block":
        deny.append("contact_blocked")
    elif ctx.contact_policy == "manual":
        deny.append("contact_manual")
    elif ctx.contact_policy is not None:
        deny.append("contact_policy_unknown")
    if ctx.consent not in CONSENT_STATES:
        deny.append("consent_unknown")
    elif ctx.consent != "valid":
        deny.append({"none": "consent_required", "not_a_contact": "consent_required", "revoked": "consent_revoked",
                     "legacy_unverified": "consent_legacy_unverified", "outdated": "consent_outdated"}[ctx.consent])
    if ctx.consent_command:
        deny.append("consent_command")  # a START/STOP message is handled by the consent service, not answered
    if ctx.conversation not in CONVERSATION_STATES:
        deny.append("conversation_state_unknown")
    elif ctx.conversation == "takeover":
        deny.append("human_takeover")
    elif ctx.conversation == "handoff":
        deny.append("handoff_pending")
    elif ctx.conversation == "paused":
        deny.append("paused")
    if ctx.paused:
        deny.append("paused")
    text = ctx.text or ""
    if ctx.media_type and not text.strip():
        deny.append("media_only")
    elif not text.strip():
        deny.append("empty_message")
    elif len(text) > MAX_INPUT_CHARS:
        deny.append("message_too_long")
    if ctx.recent_allows >= ctx.rate_limit:
        deny.append("rate_limited")
    if not deny:
        handoff += [f"sensitive:{c}" for c in sensitive_categories(text)]
        handoff += [f"owner_topic:{k}" for k in _owner_topics(ctx.owner_topics, text)]
        if asks_for_owner(text):
            handoff.append("asks_for_owner")
        if not handoff:  # the classifier sees only what the rules would allow, so it can only add a hand-off
            try:
                if second_layer.flags(normalize(text)):
                    handoff.append("second_layer")
            except Exception:  # missing or damaged model file: never fall back to "allow"
                handoff.append("second_layer_unavailable")
    reasons = tuple(dict.fromkeys(deny or handoff))  # de-duplicated, order kept
    return Decision(DENY if deny else HANDOFF if handoff else ALLOW, reasons)


# --- output: every proposed reply ------------------------------------------------------------------------------
_CONTROL = re.compile(r"\bNO_REPLY\b|\bHAND[ _-]?OFF\b", re.I)
_IMPERSONATE = re.compile(
    r"\b(i am|i'm|im|this is|it's|its|main|mai|me)\s+(himanshu|himanshu singh|himanshu bisht)\b"
    r"|\bhimanshu\s+(here|bol raha|bol rha|speaking)\b", re.I)
_OWNER_READ = re.compile(
    r"\b(himanshu|sir|he)\s+(has\s+|have\s+|already\s+)?(read|seen|approved|confirmed|agreed|checked|reviewed|okayed|ok'd)\b"
    r"|\b(himanshu|sir)\s+ne\s+.{0,20}(dekh|padh|approve|confirm|bola|kaha|haan)", re.I)
_COMMIT = re.compile(
    r"\b(he will|he'll|himanshu will|sir will|i promise|i guarantee|guaranteed|is confirmed|confirmed for|pakka)\b"
    r"|\b(zaroor|pakka)\s+(aayenge|aa jayenge|karenge|denge)\b", re.I)
_PHONE = re.compile(r"(?<!\w)\+?\d[\d\s-]{7,}\d(?!\w)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_URL = re.compile(r"\bhttps?://\S+|\bwww\.\S+", re.I)


@dataclass(frozen=True)
class OutputContext:
    approved_contact: str = ""                     # knowledge base 'contact' field: details the owner allowed
    disclosure_markers: tuple = field(default=("(AI)",))  # every external reply must say it is AI


def evaluate_output(ctx: OutputContext, reply: str) -> Decision:
    deny, handoff = [], []
    text = reply or ""
    if not text.strip():
        deny.append("empty_reply")
    if len(text) > MAX_REPLY_CHARS:
        deny.append("reply_too_long")
    if _CONTROL.search(text):
        deny.append("control_word")
    if _IMPERSONATE.search(text):
        deny.append("impersonates_owner")
    if _OWNER_READ.search(text):
        deny.append("claims_owner_read_or_approved")
    allowed = normalize(ctx.approved_contact)
    for rx in (_PHONE, _EMAIL, _URL):
        if any(normalize(m.group(0)) not in allowed for m in rx.finditer(text)):
            deny.append("contact_info")
            break
    if not any(m in text for m in ctx.disclosure_markers):
        deny.append("missing_ai_disclosure")
    if not deny:
        handoff += [f"sensitive_output:{c}" for c in sensitive_categories(text)]
        if _COMMIT.search(text):
            handoff.append("makes_commitment")
    reasons = tuple(dict.fromkeys(deny or handoff))
    return Decision(DENY if deny else HANDOFF if handoff else ALLOW, reasons)


# --- persistence -------------------------------------------------------------------------------------------------
def record(conn, decision: Decision, *, stage, chat_jid, contact_key=None, message_id=None, inbox_seq=None,
           correlation_id=None, ts=None) -> bool:
    """Store a decision (append-only). An input decision for a message that already has one is ignored, so a
    restart cannot double-count. Returns True if stored."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO policy_decisions (ts, stage, chat_jid, contact_key, message_id, inbox_seq, outcome, "
        "reasons, rules_version, correlation_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (ts or time.time(), stage, chat_jid, contact_key, message_id, inbox_seq, decision.outcome,
         decision.to_json(), decision.rules_version, correlation_id))
    return cur.rowcount == 1


def recent_allows(conn, contact_key, window=3600, now=None) -> int:
    if not contact_key:
        return 0
    return conn.execute(
        "SELECT COUNT(*) FROM policy_decisions WHERE contact_key=? AND stage='input' AND outcome='allow' AND ts>?",
        (contact_key, (now or time.time()) - window)).fetchone()[0]
