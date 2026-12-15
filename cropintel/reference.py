"""Crop reference knowledge (written once, every value with its source).

* DURATION  – sowing → harvest days per crop × season (typical Indian varieties).
* REF_SOW   – national reference sowing window, used ONLY when no contingency plan anywhere in India lists the crop × season
              (last step of the fallback chain, labelled "Reference").
* stages()  – stage table in days after sowing (DAS) for a given duration: crop-specific published tables where they exist
              (rice, wheat, maize, groundnut, cotton, mustard, gram, moong, urad, sugarcane – from the v4 references), otherwise
              FAO-56 stage-length shares (initial / development / mid / late) scaled to the Indian duration.
Buckets are the 7 columns of the Ideal_Crop_Window tab.
"""
BUCKETS = ['Land Prep', 'Sowing', 'Germination', 'Vegetative', 'Flowering', 'Grain Fill/Maturity', 'Harvest']
MACHINERY = {'Land Prep': 'Tillage', 'Sowing': 'Seeding / transplanting', 'Germination': 'No machinery needed', 'Vegetative': 'Spraying',
             'Flowering': 'Spraying', 'Grain Fill/Maturity': 'No machinery needed', 'Harvest': 'Harvesting'}

REFS = {
    'DUR': 'Typical duration of Indian varieties (ICAR Handbook of Agriculture; state agricultural university packages of practice)',
    'REF_SOW': 'Standard Indian crop season (ICAR Handbook of Agriculture / DES crop calendar) – used only when no ICAR-CRIDA plan in '
               'India lists this crop and season',
    'FAO56': 'FAO-56 (Allen et al. 1998) Table 11 – shares of initial / development / mid-season / late-season stages, scaled to the '
             'Indian duration',
    'RICE': 'Rice: nursery 21-30 d; heading ≈30 d before maturity, panicle initiation ≈35 d before heading (PROSEA / IRRI Yoshida); '
            'milk +7 d, dough +14 d after heading (LSU AgCenter)',
    'WHEAT': 'Wheat: CRI 20-25, tillering 26-30, jointing 45-60, booting 70-75, heading 85-90, milk 100-105, dough 105-120 DAS (ICAR-IIWBR)',
    'MAIZE': 'Maize: 50 % tasseling 47-56, silking 50-60 DAS; physiological maturity 80-95 DAS (TNAU / Madras Agric. J.)',
    'GROUNDNUT': 'Groundnut: flowering 25-30, pegging 40-45, pod development from 45 DAS, maturity 105-130 DAS (TNAU)',
    'COTTON': 'Cotton: squaring 35-47, flowering 55-65, boll development 70-80 DAS, picking from ≈106 DAS (ICAR-CICR)',
    'MUSTARD': 'Rapeseed-mustard: bud formation 40-45, flowering 46-50, siliqua formation 70-80 DAS (ICAR-DRMR)',
    'GRAM': 'Chickpea: 50 % flowering 41-57, pod filling 55-65 DAS (ICAR-IIPR)',
    'PULSES': 'Moong / urad: 50 % flowering 26-50 DAS, maturity 56-90 DAS (TNAU varietal data)',
    'SUGARCANE': 'Sugarcane by crop age: germination 1-35, tillering 36-100, grand growth 101-270, maturity 271 DAP to harvest (TNAU)',
}

D = {  # crop → season → (min, max) days sowing → harvest
    'Rice': {'Kharif': (120, 150), 'Rabi': (130, 160), 'Summer': (100, 125)},
    'Wheat': {'Rabi': (115, 140)},
    'Maize': {'Kharif': (90, 110), 'Rabi': (110, 140), 'Summer': (85, 100)},
    'Jowar': {'Kharif': (100, 120), 'Rabi': (110, 125), 'Summer': (90, 110)},
    'Bajra': {'Kharif': (75, 95), 'Summer': (75, 90)},
    'Ragi': {'Kharif': (100, 120), 'Rabi': (105, 120), 'Summer': (100, 115)},
    'Small Millets': {'Kharif': (75, 110)},
    'Barley': {'Rabi': (110, 130)},
    'Tur': {'Kharif': (150, 200), 'Rabi': (120, 150)},
    'Gram': {'Rabi': (95, 125)},
    'Moong': {'Kharif': (60, 75), 'Rabi': (65, 75), 'Summer': (60, 70)},
    'Urad': {'Kharif': (70, 90), 'Rabi': (75, 90), 'Summer': (70, 80)},
    'Lentil': {'Rabi': (110, 130)},
    'Other Pulses': {'Kharif': (80, 110), 'Rabi': (100, 130), 'Summer': (60, 80)},
    'Groundnut': {'Kharif': (100, 130), 'Rabi': (110, 130), 'Summer': (110, 130)},
    'Sesamum': {'Kharif': (80, 95), 'Rabi': (85, 95), 'Summer': (85, 95)},
    'Rapeseed & Mustard': {'Rabi': (110, 145)},
    'Soybean': {'Kharif': (90, 115)},
    'Sunflower': {'Kharif': (90, 105), 'Rabi': (95, 105), 'Summer': (90, 100)},
    'Safflower': {'Rabi': (120, 140)},
    'Linseed': {'Rabi': (120, 145)},
    'Castorseed': {'Kharif': (150, 210), 'Rabi': (150, 180)},
    'Nigerseed': {'Kharif': (90, 110), 'Rabi': (95, 110)},
    'Cotton': {'Kharif': (150, 180)},
    'Jute': {'Kharif': (100, 120)},
    'Mesta': {'Kharif': (120, 150)},
    'Jute & Mesta': {'Kharif': (100, 150)},
    'Sannhemp': {'Kharif': (100, 130)},
    'Sugarcane': {'Whole Year': (300, 365)},
    'Tobacco': {'Kharif': (110, 140), 'Rabi': (110, 140)},
    'Guarseed': {'Kharif': (90, 120)},
    'Potato': {'Rabi': (90, 120), 'Kharif': (90, 110)},
    'Onion': {'Rabi': (120, 150), 'Kharif': (100, 130)},
}
GENERIC_DUR = {'Kharif': (100, 130), 'Rabi': (110, 140), 'Summer': (80, 100), 'Whole Year': (300, 365)}

REF_SOW = {  # crop → season → (start month, start week, end month, end week)
    'Rice': {'Kharif': (6, 1, 7, 4), 'Rabi': (11, 1, 12, 4), 'Summer': (1, 1, 2, 4)},
    'Wheat': {'Rabi': (11, 1, 12, 2)},
    'Maize': {'Kharif': (6, 2, 7, 3), 'Rabi': (10, 1, 11, 2), 'Summer': (1, 3, 2, 4)},
    'Jowar': {'Kharif': (6, 2, 7, 2), 'Rabi': (9, 3, 10, 3), 'Summer': (1, 3, 2, 3)},
    'Bajra': {'Kharif': (6, 4, 7, 3), 'Summer': (2, 3, 3, 3)},
    'Ragi': {'Kharif': (6, 1, 8, 2), 'Rabi': (9, 1, 10, 2), 'Summer': (12, 3, 1, 3)},
    'Small Millets': {'Kharif': (6, 3, 7, 4)},
    'Barley': {'Rabi': (10, 4, 11, 4)},
    'Tur': {'Kharif': (6, 2, 7, 3), 'Rabi': (9, 2, 10, 2)},
    'Gram': {'Rabi': (10, 2, 11, 3)},
    'Moong': {'Kharif': (7, 1, 7, 4), 'Rabi': (10, 1, 11, 2), 'Summer': (3, 1, 4, 2)},
    'Urad': {'Kharif': (6, 4, 7, 4), 'Rabi': (10, 1, 11, 2), 'Summer': (2, 3, 3, 4)},
    'Lentil': {'Rabi': (10, 3, 11, 3)},
    'Other Pulses': {'Kharif': (7, 1, 8, 4), 'Rabi': (10, 1, 11, 3), 'Summer': (2, 3, 3, 4)},
    'Groundnut': {'Kharif': (6, 2, 7, 3), 'Rabi': (11, 1, 12, 2), 'Summer': (1, 1, 2, 2)},
    'Sesamum': {'Kharif': (6, 3, 7, 3), 'Rabi': (9, 1, 10, 2), 'Summer': (2, 1, 3, 2)},
    'Rapeseed & Mustard': {'Rabi': (10, 1, 11, 1)},
    'Soybean': {'Kharif': (6, 3, 7, 2)},
    'Sunflower': {'Kharif': (7, 1, 8, 2), 'Rabi': (10, 1, 11, 2), 'Summer': (1, 2, 2, 3)},
    'Safflower': {'Rabi': (9, 4, 10, 4)},
    'Linseed': {'Rabi': (10, 2, 11, 2)},
    'Castorseed': {'Kharif': (6, 4, 8, 2), 'Rabi': (9, 2, 10, 2)},
    'Nigerseed': {'Kharif': (7, 2, 8, 3), 'Rabi': (9, 1, 9, 4)},
    'Cotton': {'Kharif': (5, 2, 7, 2)},
    'Jute': {'Kharif': (3, 2, 5, 2)},
    'Mesta': {'Kharif': (5, 1, 6, 2)},
    'Jute & Mesta': {'Kharif': (3, 2, 6, 2)},
    'Sannhemp': {'Kharif': (6, 1, 7, 2)},
    'Sugarcane': {'Whole Year': (1, 2, 3, 4)},
    'Tobacco': {'Kharif': (8, 1, 10, 2), 'Rabi': (10, 1, 11, 2)},
    'Guarseed': {'Kharif': (7, 1, 7, 4)},
    'Potato': {'Rabi': (10, 2, 11, 3), 'Kharif': (6, 1, 7, 2)},
    'Onion': {'Rabi': (11, 1, 12, 3), 'Kharif': (6, 2, 7, 3)},
}
GENERIC_SOW = {'Kharif': (6, 2, 7, 3), 'Rabi': (10, 2, 11, 3), 'Summer': (2, 1, 3, 2), 'Whole Year': (1, 2, 3, 4)}

# FAO-56 Table 11 stage lengths (initial, development, mid, late) → shares
FAO = {'Jowar': (20, 35, 40, 30), 'Bajra': (15, 25, 40, 25), 'Ragi': (15, 25, 40, 25), 'Small Millets': (15, 25, 40, 25),
       'Barley': (15, 25, 50, 30), 'Tur': (20, 30, 40, 20), 'Lentil': (20, 30, 60, 40), 'Other Pulses': (20, 30, 40, 20),
       'Guarseed': (20, 30, 40, 20), 'Soybean': (15, 15, 40, 15), 'Sesamum': (20, 30, 40, 20), 'Sunflower': (25, 35, 45, 25),
       'Safflower': (20, 35, 45, 25), 'Linseed': (25, 35, 50, 40), 'Castorseed': (25, 40, 65, 50), 'Nigerseed': (20, 30, 40, 20),
       'Jute': (25, 35, 45, 20), 'Mesta': (25, 35, 45, 20), 'Jute & Mesta': (25, 35, 45, 20), 'Sannhemp': (25, 35, 45, 20),
       'Tobacco': (10, 20, 30, 30), 'Potato': (25, 30, 45, 30), 'Onion': (15, 25, 70, 40)}
GROUP_NAMES = {  # (vegetative, flowering, filling) stage names by crop group
    'cereal': ('Tillering / vegetative growth', 'Heading / flowering', 'Grain filling – maturity'),
    'legume': ('Branching / vegetative growth', 'Flowering', 'Pod filling – maturity'),
    'oilseed': ('Vegetative growth', 'Flowering', 'Seed filling – maturity'),
    'fibre': ('Vegetative growth (stem elongation)', 'Flowering (fibre crop harvested at early pod)', 'Fibre maturity'),
    'tuber': ('Vegetative growth', 'Tuber / bulb initiation', 'Tuber / bulb bulking – maturity'),
}
GROUP = {'Jowar': 'cereal', 'Bajra': 'cereal', 'Ragi': 'cereal', 'Small Millets': 'cereal', 'Barley': 'cereal',
         'Tur': 'legume', 'Lentil': 'legume', 'Other Pulses': 'legume', 'Guarseed': 'legume', 'Soybean': 'legume',
         'Sesamum': 'oilseed', 'Sunflower': 'oilseed', 'Safflower': 'oilseed', 'Linseed': 'oilseed', 'Castorseed': 'oilseed',
         'Nigerseed': 'oilseed', 'Tobacco': 'oilseed', 'Jute': 'fibre', 'Mesta': 'fibre', 'Jute & Mesta': 'fibre',
         'Sannhemp': 'fibre', 'Potato': 'tuber', 'Onion': 'tuber'}

# crop-specific tables at a reference duration: (bucket, stage name, start DAS) – scaled to the actual duration
SPECIFIC = {
    'Wheat': (130, 'WHEAT', [('Germination', 'Germination – crown root initiation', 1), ('Vegetative', 'Tillering – jointing – booting', 26),
                             ('Flowering', 'Heading / flowering (anthesis)', 85), ('Grain Fill/Maturity', 'Grain filling (milk → dough)', 100)]),
    'Maize': (100, 'MAIZE', [('Germination', 'Emergence', 1), ('Vegetative', 'Vegetative growth (V6 – V12)', 12),
                             ('Flowering', 'Tasseling – silking', 50), ('Grain Fill/Maturity', 'Grain filling (blister → dent)', 60)]),
    'Groundnut': (115, 'GROUNDNUT', [('Germination', 'Emergence', 1), ('Vegetative', 'Vegetative growth', 12),
                                     ('Flowering', 'Flowering – pegging', 27), ('Grain Fill/Maturity', 'Pod development – pod filling', 45)]),
    'Cotton': (165, 'COTTON', [('Germination', 'Emergence', 1), ('Vegetative', 'Vegetative growth – squaring', 15),
                               ('Flowering', 'Flowering – boll formation', 60), ('Grain Fill/Maturity', 'Boll development – boll opening', 75)]),
    'Rapeseed & Mustard': (125, 'MUSTARD', [('Germination', 'Emergence', 1), ('Vegetative', 'Rosette / vegetative – bud formation', 12),
                                            ('Flowering', 'Flowering', 46), ('Grain Fill/Maturity', 'Siliqua formation – seed filling', 70)]),
    'Gram': (110, 'GRAM', [('Germination', 'Emergence', 1), ('Vegetative', 'Branching / vegetative growth', 12),
                           ('Flowering', 'Flowering (50 %)', 45), ('Grain Fill/Maturity', 'Pod initiation – pod filling', 60)]),
    'Moong': (68, 'PULSES', [('Germination', 'Emergence', 1), ('Vegetative', 'Vegetative growth', 8),
                             ('Flowering', 'Flowering – pod formation', 30), ('Grain Fill/Maturity', 'Pod filling – maturity', 45)]),
    'Urad': (80, 'PULSES', [('Germination', 'Emergence', 1), ('Vegetative', 'Vegetative growth', 8),
                            ('Flowering', 'Flowering – pod formation', 33), ('Grain Fill/Maturity', 'Pod filling – maturity', 50)]),
}


def duration(crop, season):
    d = D.get(crop, {})
    if season in d:
        return d[season], REFS['DUR']
    if d:
        return list(d.values())[0], REFS['DUR'] + ' (nearest season)'
    return GENERIC_DUR.get(season, (100, 130)), REFS['DUR'] + ' (season average)'


def ref_sowing(crop, season):
    w = REF_SOW.get(crop, {}).get(season)
    return (w, REFS['REF_SOW']) if w else (GENERIC_SOW.get(season, (6, 2, 7, 3)), REFS['REF_SOW'] + ' (season standard)')


def stages(crop, dur):
    """→ list of (bucket, stage name, start DAS) covering all 7 buckets in order; Harvest starts at `dur`.
    Sugarcane has no flowering phase in the cane cycle: its Flowering bucket carries the grand-growth phase name with the note."""
    pre = [('Land Prep', 'Land preparation', -21), ('Sowing', 'Sowing / planting', 0)]
    if crop == 'Rice':
        h = dur - 30
        body = [('Germination', 'Nursery – transplanting – establishment', 1), ('Vegetative', 'Tillering – panicle initiation', 30),
                ('Flowering', 'Heading / flowering', h), ('Grain Fill/Maturity', 'Grain filling (milk → dough) – maturity', h + 7)]
        return pre + body + [('Harvest', 'Physiological maturity – harvest', dur)], REFS['RICE']
    if crop == 'Sugarcane':
        k = dur / 365
        body = [('Germination', 'Germination / sprouting', 1), ('Vegetative', 'Tillering', round(36 * k)),
                ('Flowering', 'Grand growth / stalk elongation (cane cycle has no flowering stage)', round(101 * k)),
                ('Grain Fill/Maturity', 'Maturity / ripening', round(271 * k))]
        return pre + body + [('Harvest', 'Harvest (ratoon follows)', dur)], REFS['SUGARCANE']
    if crop in SPECIFIC:
        ref_d, ref, body = SPECIFIC[crop]
        k = dur / ref_d
        return pre + [(b, n, max(1, round(s * k))) for b, n, s in body] + [('Harvest', 'Physiological maturity – harvest', dur)], REFS[ref]
    ini, dev, mid, late = FAO.get(crop, (20, 30, 40, 20))
    tot = ini + dev + mid + late
    veg, flo, fill = GROUP_NAMES[GROUP.get(crop, 'cereal')]
    s_veg = round(dur * ini / tot)
    s_flo = round(dur * (ini + dev) / tot)
    s_fill = round(dur * (ini + dev + 0.4 * mid) / tot)
    body = [('Germination', 'Germination – establishment', 1), ('Vegetative', veg, max(2, s_veg)),
            ('Flowering', flo, s_flo), ('Grain Fill/Maturity', fill, s_fill)]
    return pre + body + [('Harvest', 'Harvest', dur)], REFS['FAO56']
