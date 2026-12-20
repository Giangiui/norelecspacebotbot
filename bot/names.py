"""Comuni campani per i nomi dei pianeti, in MAIUSCOLO con la provincia: 'ACERRA (NA)'."""

_BY_PROVINCE = {
    "NA": """Acerra|Afragola|Agerola|Anacapri|Arzano|Bacoli|Boscoreale|Boscotrecase|Brusciano|Caivano|Camposano|
Capri|Casalnuovo di Napoli|Casamicciola Terme|Casoria|Castellammare di Stabia|Cercola|Cicciano|Cimitile|
Ercolano|Forio|Frattamaggiore|Frattaminore|Giugliano in Campania|Gragnano|Grumo Nevano|Ischia|Lacco Ameno|
Lettere|Mariglianella|Marigliano|Massa Lubrense|Melito di Napoli|Meta|Nola|Ottaviano|Palma Campania|
Piano di Sorrento|Pimonte|Poggiomarino|Pollena Trocchia|Pomigliano d'Arco|Pompei|Portici|Pozzuoli|Procida|
Qualiano|Quarto|San Giorgio a Cremano|San Giuseppe Vesuviano|San Sebastiano al Vesuvio|Sant'Anastasia|
Sant'Antimo|Scisciano|Somma Vesuviana|Sorrento|Striano|Terzigno|Torre Annunziata|Torre del Greco|Trecase|
Vico Equense|Villaricca|Visciano|Volla""",
    "SA": """Agropoli|Amalfi|Angri|Atena Lucana|Atrani|Baronissi|Capaccio|Cava de' Tirreni|Cetara|Conca dei Marini|
Eboli|Furore|Giffoni Valle Piana|Maiori|Minori|Montecorvino Rovella|Nocera Inferiore|Nocera Superiore|Padula|
Pagani|Positano|Praiano|Ravello|Roccapiemonte|Sala Consilina|Sapri|Sarno|Scafati|Vallo della Lucania""",
    "CE": """Ailano|Alife|Alvignano|Arienzo|Aversa|Calvi Risorta|Capua|Carinaro|Carinola|Casal di Principe|Casapulla|
Caserta|Castel Volturno|Cellole|Gricignano di Aversa|Lusciano|Maddaloni|Marcianise|Mondragone|Orta di Atella|
Parete|Piedimonte Matese|Pietramelara|Roccamonfina|San Nicola la Strada|San Prisco|Sessa Aurunca|Sparanise|
Succivo|Teano|Teverola|Trentola Ducenta|Vitulazio""",
    "BN": """Airola|Amorosi|Apice|Arpaia|Baselice|Benevento|Bonea|Buonalbergo|Campoli del Monte Taburno|Castelvenere|
Cautano|Ceppaloni|Circello|Colle Sannita|Cusano Mutri|Dugenta|Foglianise|Fragneto Monforte|Frasso Telesino|
Guardia Sanframondi|Montesarchio|Morcone|Paduli|Pago Veiano|Paolisi|Paupisi|Pietrelcina|Pontelandolfo|Ponte|
Puglianello|Reino|San Marco dei Cavoti|Sant'Agata de' Goti|Sassinoro|Solopaca|Telese Terme|Tocco Caudio|Vitulano""",
    "AV": """Aquilonia|Ariano Irpino|Atripalda|Avella|Baiano|Bisaccia|Calitri|Cervinara|Flumeri|Grottaminarda|
Guardia Lombardi|Lacedonia|Lauro|Lioni|Mercogliano|Mirabella Eclano|Monteforte Irpino|Montoro|
Mugnano del Cardinale|Quadrelle|Sant'Angelo dei Lombardi|Serino|Sirignano|Solofra|Taurano|Vallata""",
}

CAMPANIA_COMUNI = [
    f"{n.strip().upper()} ({prov})"
    for prov, block in _BY_PROVINCE.items()
    for n in block.replace("\n", "").split("|")
    if n.strip()
]


SHIP_NAMES = [
    "VESUVIO IN ERUZIONE",
    "CIRCUMVESUVIANA EXPRESS",
    "TANGENZIALE DI NAPOLI",
    "SBRIGATI CHE HO FRETTA",
    "SOLO PALLONE D'ORO",
    "CAFFE CORRETTO 9000",
    "FRODE TELECOMANDO",
    "CORRIERE ESPRESSO",
    "PIZZA A PORTAFOGLIO",
    "NAPOLI CENTRALE",
    "TRAGHETTO PER ISCHIA",
    "AUTOVELOX GALATTICO",
    "SFRATTATO STELLARE",
    "SPACCHETTAMENTO TURBO",
    "MOTORINO TRUCCATO",
    "PALLA GRIGIA VOLANTE",
    "MARCO ALLA RISCOSSA",
    "TAXI ABUSIVO MK6",
    "ZTL DISATTIVATA",
    "TELEPASS ILLIMITATO",
    "SCAMBIO DI CORSIA",
    "PARCHEGGIO IN DOPPIA",
    "SFANALATA COSMICA",
    "PANE E PANELLE 2.0",
]

import random
import re

PLANET_NAME_MAX_LEN = 32
INSULT_TARGET = "[REDACTED]#189"

_INSULT_WORDS = [
    "MERDA",
    "SCHIFO",
    "CESSO",
    "BIDONE",
    "PIPPA",
    "SEGA",
    "FALLITO",
    "INUTILE",
    "PAGLIACCIO",
    "BUFFONE",
    "VERME",
    "RIFIUTO",
    "PATETICO",
    "SFIGATO",
    "SPAZZATURA",
    "PENA",
    "ROTTAME",
    "NULLITÀ",
    "DISASTRO",
    "TRAGEDIA",
    "VERGOGNA",
    "SCARSO",
    "IMBARAZZO",
    "RIDICOLO",
    "ZERBINO",
    "SCARTATO",
    "RELITTO",
    "RUDERE",
    "SCORIA",
    "FECCIA",
    "LATRINA",
    "FOGNA",
    "CLOACA",
    "RUMENTA",
    "MONNEZZA",
    "PATTUME",
    "SCEMPIO",
    "ABORTO",
    "DISGRAZIA",
    "MISERIA",
    "ROVINA",
    "CAPRA",
    "ASINO",
    "SOMARO",
    "COGLIONE",
    "STRONZO",
    "PIRLA",
    "BABBEO",
    "CRETINO",
    "IDIOTA",
    "IMBECILLE",
    "DEFICIENTE",
    "RITARDATO",
    "INCAPACE",
    "INDEGNO",
    "PEZZENTE",
    "ACCATTONE",
    "BARBONE",
    "VOMITO",
    "LETAME",
    "BOIA",
    "LURIDO",
    "SUDICIO",
    "MARCIO",
    "PUTRIDO",
    "FETIDO",
    "VISCIDO",
    "INFAME",
    "VIGLIACCO",
    "CODARDO",
    "CONIGLIO",
    "VERGOGNOSO",
    "PENOSO",
    "LAMENTOSO",
    "NOIOSO",
    "FASTIDIOSO",
    "INSOPPORTABILE",
    "INGUARDABILE",
    "INESISTENTE",
    "FINITO",
    "CAZZONE",
    "MINCHIONE",
    "SCEMO",
    "TONTO",
    "STOLTO",
    "SCIOCCO",
    "BALORDO",
    "OTTUSO",
    "ZUCCONE",
    "GRULLO",
    "GONZO",
    "MULO",
    "BROCCO",
    "RONZINO",
    "CIUCO",
    "MERLUZZO",
    "POLLO",
    "BACCALA",
    "MOLLUSCO",
    "AMEBA",
    "LARVA",
    "TARLO",
    "PIDOCCHIO",
    "ZECCA",
    "CIMICE",
    "BLATTA",
    "RATTO",
    "PANTIGANA",
    "PUZZOLA",
    "SCIACALLO",
    "AVVOLTOIO",
    "IENA",
    "TALPA",
    "COZZA",
    "LUMACA",
    "BRADIPO",
    "MUMMIA",
    "FOSSILE",
    "REPERTO",
    "CAROGNA",
    "CARCASSA",
    "CADAVERE",
    "ZAVORRA",
    "PIOMBO",
    "MATTONE",
    "MACIGNO",
    "CATORCIO",
    "BARACCA",
    "BARACCONE",
    "CIRCO",
    "FARSA",
    "BURLA",
    "MACCHIETTA",
    "MANICHINO",
    "BURATTINO",
    "PUPAZZO",
    "MARIONETTA",
    "PASTICCIONE",
    "MALDESTRO",
    "IMBRANATO",
    "IMPACCIATO",
    "GOFFO",
    "RINTONTO",
    "RIMBAMBITO",
    "SUONATO",
    "STORDITO",
    "PALLONARO",
    "CIARLATANO",
    "IMPOSTORE",
    "TRUFFATORE",
    "FANFARONE",
    "SBORONE",
    "SMARGIASSO",
    "GUITTO",
    "MENDICANTE",
    "PARASSITA",
    "SANGUISUGA",
    "IETTATORE",
    "MENAGRAMO",
    "PERDENTE",
    "ULTIMO",
    "SCARPONE",
    "CIABATTA",
    "POLTRONE",
    "FANNULLONE",
    "SFATICATO",
    "LAVATIVO",
    "SCHIAPPA",
    "MELMA",
    "FANGO",
    "MUFFA",
    "RUGGINE",
    "CROSTA",
    "TARMA",
    "CIARPAME",
    "FERRAGLIA",
    "DETRITO",
    "SPURGO",
    "DILETTANTE",
    "PIVELLO",
    "SPOCCHIOSO",
    "ARROGANTE",
    "BORIOSO",
    "PALLOSO",
    "FRIGNONE",
    "LAGNA",
    "FIFONE",
    "DISERTORE",
    "TRADITORE",
    "FALSARIO",
    "IPOCRITA",
    "BUGIARDO",
    "CONTAPALLE",
    "MEZZACALZA",
    "MEZZASEGA",
    "MEZZAPIPPA",
    "SCADENTE",
    "MEDIOCRE",
    "INFIMO",
    "EVANESCENTE",
    "FUMOSO",
    "SFIATATO",
    "BOLLITO",
    "COTTO",
    "BRUCIATO",
    "STRACOTTO",
    "SCADUTO",
    "FRITTO",
    "FUSO",
    "SBIELLATO",
    "GRIPPATO",
    "INCHIODATO",
    "ARENATO",
    "AFFONDATO",
    "NAUFRAGATO",
    "ASFALTATO",
    "PIALLATO",
    "UMILIATO",
    "SCHIACCIATO",
    "ZIMBELLO",
    "LACCHE",
    "VALLETTO",
    "LECCAPIEDI",
    "LECCACULO",
    "RUFFIANO",
    "LECCHINO",
    "SERVILE",
    "SUCCUBE",
    "SOTTOMESSO",
    "DECOMPOSTO",
    "RANCIDO",
    "AVARIATO",
    "INACIDITO",
    "TOSSICO",
    "PUZZOLENTE",
    "FETENTE",
    "IMMONDO",
    "SOZZO",
    "SPORCO",
    "UNTUOSO",
    "BAVOSO",
    "MELMOSO",
    "TORBIDO",
    "SQUALLIDO",
    "MESCHINO",
    "GRETTO",
    "MISERO",
    "PIETOSO",
    "RIPUGNANTE",
    "RIBUTTANTE",
    "NAUSEANTE",
    "ORRIBILE",
    "ORRENDO",
    "OBBROBRIO",
    "ROGNOSO",
    "PIAGA",
    "FLAGELLO",
    "DISFATTA",
    "FALLIMENTO",
    "BOCCIATO",
    "SILURATO",
    "BANNATO",
    "AZZERATO",
]

KIO_INSULTS = [f"{INSULT_TARGET} {word}" for word in _INSULT_WORDS]
_INSULT_UPPER = {s.upper() for s in KIO_INSULTS}
_ROMAN_INSULT_RE = re.compile(r"^(.+?) ([IVXLCDM]+)$")
_ROMAN_TABLE = (
    (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
    (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
    (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
)
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def int_to_roman(n):
    """Converte un intero positivo in numero romano maiuscolo."""
    if n <= 0:
        raise ValueError("I numeri romani richiedono interi >= 1")
    out = []
    rem = n
    for val, sym in _ROMAN_TABLE:
        while rem >= val:
            out.append(sym)
            rem -= val
    return "".join(out)


def _roman_to_int(token):
    """Converte una stringa romana canonica in intero, oppure None se non valida."""
    total = 0
    prev = 0
    for ch in reversed(token):
        val = _ROMAN_VALUES.get(ch)
        if val is None:
            return None
        total += -val if val < prev else val
        prev = val
    return total if total > 0 and int_to_roman(total) == token else None


def strip_waypoint_symbol(name, wp_sym="★"):
    """Rimuove l'eventuale prefisso waypoint dal nome del pianeta."""
    s = (name or "").strip()
    if wp_sym and s.startswith(wp_sym):
        s = s[len(wp_sym):].strip()
    return s


def format_insult_name(base, num=None, wp_sym=""):
    """Formatta `<wp_sym> <base> <ROMAN>` rispettando il limite di 32 caratteri."""
    prefix = f"{wp_sym} " if wp_sym else ""
    suffix = f" {int_to_roman(num)}" if num is not None else ""
    max_base = PLANET_NAME_MAX_LEN - len(prefix) - len(suffix)
    return f"{prefix}{base[:max_base].rstrip()}{suffix}"


def insult_roman_level(clean_name):
    """Restituisce 1 per insulto base valido, il valore >=2 per suffisso romano, oppure None."""
    upper = (clean_name or "").strip().upper()
    if upper in _INSULT_UPPER:
        return 1
    m = _ROMAN_INSULT_RE.match(upper)
    if not m:
        return None
    val = _roman_to_int(m.group(2))
    if val is None or val < 2:
        return None
    base_part = m.group(1).strip()
    if base_part in _INSULT_UPPER or (
        len(base_part) >= len(INSULT_TARGET) + 3
        and any(b[:len(base_part)].rstrip() == base_part for b in _INSULT_UPPER)
    ):
        return val
    return None


def is_valid_insult_name(clean_name):
    """True se il nome (senza prefisso ★) è un insulto valido del target attuale, anche con numero romano."""
    return insult_roman_level(clean_name) is not None


def next_insult_name(used_fulls, is_wp=False, wp_sym="★", pool=None):
    """Sceglie un insulto non usato da `pool`; se sono tutti esauriti numera in romano (II, III, ...)."""
    candidates = list(pool or KIO_INSULTS)
    random.shuffle(candidates)
    num = None
    while True:
        for base in candidates:
            plain = format_insult_name(base, num=num, wp_sym="")
            starred = format_insult_name(base, num=num, wp_sym=wp_sym) if wp_sym else plain
            if plain.upper() not in used_fulls and starred.upper() not in used_fulls:
                used_fulls.add(plain.upper())
                used_fulls.add(starred.upper())
                return starred if (is_wp and wp_sym) else plain
        num = 2 if num is None else num + 1


def compute_rename_plan(mine, wp_nodes, graph_names=None, wp_sym="★", rebalance=False, force_all=False):
    """Calcola la lista (todo, plan) per rinominare i pianeti fuori formato, con waypoint errato o numerati (II+)."""
    used_fulls = {
        (name or "").strip().upper()
        for name in (graph_names or ())
        if (name or "").strip()
    }
    for p in mine.values():
        raw = (p.get("name") or "").strip()
        if not raw:
            continue
        used_fulls.add(raw.upper())
        clean = strip_waypoint_symbol(raw, wp_sym)
        lvl = insult_roman_level(clean)
        keep_base = lvl is not None and not force_all and not (rebalance and lvl >= 2)
        if keep_base or p.get("is_capital"):
            used_fulls.add(clean.upper())
            if wp_sym:
                used_fulls.add(format_insult_name(clean, wp_sym=wp_sym).upper())

    todo = []
    replace_ids = set()
    for p in sorted(mine.values(), key=lambda x: x["node_id"]):
        if p.get("is_capital"):
            continue
        pid = p["node_id"]
        old = (p.get("name") or "").strip()
        clean = strip_waypoint_symbol(old, wp_sym)
        lvl = insult_roman_level(clean)
        is_wp = pid in wp_nodes
        has_sym = bool(wp_sym and old.startswith(wp_sym))
        needs_replace = (lvl is None) or force_all or (rebalance and lvl >= 2)
        if needs_replace or (is_wp != has_sym):
            todo.append(p)
            if needs_replace:
                replace_ids.add(pid)

    plan = {}
    for p in todo:
        pid = p["node_id"]
        old = (p.get("name") or "").strip()
        clean = strip_waypoint_symbol(old, wp_sym)
        is_wp = pid in wp_nodes
        if pid not in replace_ids:
            target = format_insult_name(clean, wp_sym=wp_sym if is_wp else "")
            plan[pid] = target
            used_fulls.add(target.upper())
        else:
            plan[pid] = next_insult_name(used_fulls, is_wp=is_wp, wp_sym=wp_sym)

    return todo, plan


