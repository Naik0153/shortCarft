import re
from typing import Dict, Any

PLANS: Dict[str, Dict[str, Any]] = {
    "free": {
        "id": "free",
        "name": "Free",
        "price_usd": 0,
        "price_label": "$0",
        "monthly_credits": 50,
        "hard_stop": True,
        "rollover": False,
        "max_rollover": 0,
        "can_topup": False,
        "features": [
            "50 credits / month (hard cap)",
            "4K UHD (2160×3840) & 1080p export",
            "19-language & bilingual captions",
            "Copyright license check & attribution",
        ],
    },
    "pro": {
        "id": "pro",
        "name": "Pro",
        "price_usd": 19,
        "price_label": "$19/mo",
        "monthly_credits": 1000,
        "hard_stop": False,
        "rollover": True,
        "max_rollover": 500,
        "can_topup": True,
        "features": [
            "1,000 credits / month (+ up to 500 rollover)",
            "Buy extra credit top-up packs anytime",
            "4K UHD export + Batch Export Top 3",
            "Cloudflare R2 clip & thumbnail library",
        ],
    },
    "team": {
        "id": "team",
        "name": "Team / Business",
        "price_usd": 99,
        "price_label": "$99/mo",
        "monthly_credits": 10000,
        "hard_stop": False,
        "rollover": True,
        "max_rollover": 2500,
        "can_topup": True,
        "features": [
            "10,000 credits / month (+ up to 2,500 rollover)",
            "Volume top-up discounts",
            "Priority 4K rendering queue",
            "Shared workspace & R2 asset archive",
        ],
    },
}

TOPUP_PACKS: Dict[str, Dict[str, Any]] = {
    "topup_250": {
        "id": "topup_250",
        "name": "+250 Credits Pack",
        "credits": 250,
        "price_usd": 6,
        "price_label": "$6 one-time",
    },
    "topup_1000": {
        "id": "topup_1000",
        "name": "+1,000 Volume Pack",
        "credits": 1000,
        "price_usd": 18,
        "price_label": "$18 one-time",
    },
}

CREDIT_COSTS: Dict[str, int] = {
    "analyze_video": 1,
    "translate_captions": 1,
    "export_clip": 1,
}

# Comprehensive blocklist of disposable / temporary email providers
DISPOSABLE_EMAIL_DOMAINS = {
    "10minutemail.com", "10minutemail.net", "10minutemail.org", "10mail.org",
    "10minemail.com", "20minutemail.com", "33mail.com", "anonbox.net",
    "binkmail.com", "bobmail.info", "burnermail.io", "byom.de",
    "chammy.info", "clrmail.com", "crazymailing.com", "deadaddress.com",
    "discard.email", "discardmail.com", "disposable.com", "disposableaddress.com",
    "disposableemailaddresses.com", "disposableinbox.com", "dispostable.com",
    "dodgeit.com", "dodgit.com", "dontreg.com", "dropmail.me",
    "e4ward.com", "emailondeck.com", "emailtemporanea.com", "emailtemporario.com.br",
    "emkei.cz", "fakeinbox.com", "fakemail.net", "fakemailgenerator.com",
    "fastacura.com", "filzmail.com", "fivemail.de", "fleckens.hu",
    "garbagemail.org", "getairmail.com", "getnada.com", "getonemail.com",
    "ghosttexter.de", "gishpuppy.com", "guerrillamail.biz", "guerrillamail.com",
    "guerrillamail.de", "guerrillamail.info", "guerrillamail.net", "guerrillamail.org",
    "guerrillamailblock.com", "harakirimail.com", "hatespam.org", "hidemail.de",
    "hmamail.com", "hopemail.biz", "imgof.com", "inboxalias.com",
    "inboxbear.com", "incognitomail.com", "incognitomail.org", "instant-mail.de",
    "instantemailaddress.com", "jetable.com", "jetable.net", "jetable.org",
    "kasmail.com", "keepmymail.com", "klassmaster.com", "klzlk.com",
    "koszmail.pl", "kurzepost.de", "letthemeatspam.com", "lhsdv.com",
    "lifebyfood.com", "lookugly.com", "lortemail.dk", "lr78.com",
    "mail-temporaire.fr", "mail.by", "mail2rss.org", "mailbidon.com",
    "mailblocks.com", "mailcatch.com", "maildrop.cc", "maileater.com",
    "mailexpire.com", "mailforspam.com", "mailfreeonline.com", "mailinator.com",
    "mailinator.net", "mailinator.org", "mailinator2.com", "mailincubator.com",
    "mailismagic.com", "mailme.lv", "mailmetrash.com", "mailmoat.com",
    "mailnesia.com", "mailnull.com", "mailsac.com", "mailscrap.com",
    "mailshell.com", "mailsiphon.com", "mailtemp.info", "mailtothis.com",
    "mailzi.ru", "meltmail.com", "mintemail.com", "moakt.com",
    "mobi.web.id", "mohmal.com", "mt2014.com", "mt2015.com",
    "my10minutemail.com", "mypartyclip.de", "mytemp.email", "mytrashmail.com",
    "neomailbox.com", "nepwk.com", "nervmich.net", "nervtmich.net",
    "netmails.net", "neverbox.com", "no-spam.ws", "nobulk.com",
    "noclickemail.com", "nogmailspam.info", "nomail.xl.cx", "nomorespamemails.com",
    "nospam.ze.tc", "nospam4.us", "nospamfor.us", "nowmymail.com",
    "objectmail.com", "obobbo.com", "odaymail.com", "oneoffemail.com",
    "onewaymail.com", "oopi.org", "ordinaryamerican.net", "owlpic.com",
    "pookmail.com", "proxymail.eu", "punkass.com", "putthisinyourspamdatabase.com",
    "quickinbox.com", "rcpt.at", "recode.me", "recursor.net",
    "rtrtr.com", "safe-mail.net", "safersignup.de", "safetymail.info",
    "sandelf.de", "saynotospams.com", "selfdestructingmail.com", "sendspamhere.com",
    "sharklasers.com", "shieldedmail.com", "shiftmail.com", "shitmail.me",
    "shortmail.net", "sibmail.com", "skeefmail.com", "slaskpost.se",
    "slopsbox.com", "smellfear.com", "snakemail.com", "sneakemail.com",
    "sofort-mail.de", "sogetthis.com", "soodonims.com", "spam.la",
    "spamavert.com", "spambob.net", "spambog.com", "spambog.de",
    "spambox.us", "spamcannon.com", "spamcero.com", "spamcon.org",
    "spamcorptastic.com", "spamcowboy.com", "spamday.com", "spamex.com",
    "spamfree24.org", "spamgourmet.com", "spamherelots.com", "spamhereplease.com",
    "spamhole.com", "spaml.com", "spammotel.com", "spamobox.com",
    "spamoff.de", "spamslicer.com", "spamspot.com", "spamthis.co.uk",
    "spamtrail.com", "speed.1s.fr", "supergreatmail.com", "supermailer.jp",
    "suremail.info", "teleworm.us", "temp-mail.io", "temp-mail.org",
    "temp-mail.ru", "tempail.com", "tempalias.com", "tempe-mail.com",
    "tempemail.biz", "tempemail.co.za", "tempemail.com", "tempemail.net",
    "tempinbox.co.uk", "tempinbox.com", "tempmail.de", "tempmail.eu",
    "tempmail.it", "tempmail.org", "tempmail.us", "tempmail2.com",
    "tempmailaddress.com", "tempmailer.com", "tempomail.fr", "temporarily.de",
    "temporaryemail.net", "temporaryforwarding.com", "temporaryinbox.com",
    "thanksnospam.info", "thankyou2010.com", "thisisnotmyrealemail.com",
    "throwawayemailaddress.com", "throwawaymail.com", "tmail.ws", "tmailinator.com",
    "tradermail.info", "trash-amil.com", "trash-mail.at", "trash-mail.com",
    "trash-mail.de", "trash2009.com", "trashemail.de", "trashmail.at",
    "trashmail.com", "trashmail.de", "trashmail.me", "trashmail.net",
    "trashmail.org", "trashymail.com", "tyldd.com", "uggsrock.com",
    "wegwerfadresse.de", "wegwerfemail.com", "wegwerfemail.de", "wegwerfmail.de",
    "wegwerfmail.net", "wegwerfmail.org", "wh4f.org", "whyspam.me",
    "willselfdestruct.com", "winemaven.info", "wronghead.com", "wuzupmail.net",
    "yopmail.com", "yopmail.fr", "yopmail.net", "youmailr.com",
    "yuurok.com", "zehnminutenmail.de", "zippymail.info", "zoemail.net",
}

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})$")


def validate_non_disposable_email(email: str) -> str:
    cleaned = (email or "").strip().lower()
    m = EMAIL_RE.match(cleaned)
    if not m:
        raise ValueError("Please enter a valid email address.")
    domain = m.group(1)
    # Check exact domain and any parent domain (blocks subdomains of temp-mailers)
    parts = domain.split(".")
    for idx in range(len(parts) - 1):
        sub = ".".join(parts[idx:])
        if sub in DISPOSABLE_EMAIL_DOMAINS:
            raise ValueError(
                f"Disposable or temporary emails ({domain}) are not allowed. Please use a permanent email address."
            )
    return cleaned
