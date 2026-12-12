"""The shapes of the ten digits as the game draws them next to the tick in the corner of a tile.

Each shape is a grey picture 20 wide and 24 high (0 = ink, 255 = paper), the mean of many digits cut
from inventory screenshots and brought to one size; base64 text, rows from the top.  A digit found on
a screenshot is brought to the same size and compared with the ten shapes (localread.read_number).
"""
from __future__ import annotations

import base64
from typing import Dict

WIDTH, HEIGHT = 20, 24

_PACKED = {
    "0": (
        "/////P3jfiUnICQraNH9+/////////v9qUMfCAMFAwYeN5f9+v///////b07AQ5tvb+9gBUAKqr9///////sXgsxj+L////qoD4F"
        "Ttr//////7oqEpDx+/f49/n5pxwmk///////gxxAyvv3////+fnTXhZd//////9aD2TX+vz////9+uSCDjb//////0oKd+X7/P//"
        "//368ZQHJf//////RQt75vz8/////frzmAcg//////9ECn3n/Pz////9+vOYByD//////0ULfuf8/P////3685gJIP//////Rgt+"
        "5/z8/////frzmQkh//////9GDH7n/Pz////9+vOZCCH//////0YLfef8/P////368pkJH///////RQt95/z8/////frzmQgf////"
        "//9GC3zn/Pz////9+vOYCCH//////1EMc+L8/P////368JAJK///////Yw9d1Pr7/////fngeQw9//////+SIya+/PP8/fz0+stD"
        "HWn//////9U2CGbZ///+///kghEvsf//////+ncRHGWw4fzst3UrCWHs///////80FkNABFpkngfAAhJu/3///////370nQyHAQA"
        "ARYtY8X9/P////////78/9dYFhMSQsP9/P3/////"
    ),
    "1": (
        "/////v/7w45IOTUkLm7//v////////7++vdNLhADBgwXU/r//v////////r29qyfma52GxFC9/r+///////69/b5/P/+/99fEUb2"
        "+P////////b2+f38/fv36okOTPb4/f//////9/b9//3++/vqhhBM9vf6///////6+f3+/v/8++yHD0z29/v///////////////z7"
        "7IcPS/b4/f/////////////+/Pvshw9M9vj////////+/v/////8++uFCUf4/v7//////////v/++/f25oEHSv3//v/////////+"
        "//349PPjfwdL//7///////////7//vz49+eDCEf7/v7///////////////z77IcNSPf7/////////v7///7+/Pvrhw9N9vj+////"
        "///////////8++yHD0z2+P3///////////////z77IcPTPb3+///////+fj9/v7//PvsiBBN9vf6///////29vz//v78++yIEE32"
        "+P3///////b2+P3///z77IgOSfb4/v//////+vf2+fv8/PvrhQlH9vr/////////+vf29vj5+OZ9BET5/f7///////7/+/j49vTz"
        "44QRUP3//v////////7///z39fTlljdu/v7/////"
    ),
    "2": (
        "///++/3Xci8rJScyOKH5+/7//////vr+lTkgCAMIBwUTJGXU/P7////+/Z8jAA9ttbm3lSYACl/l/v/////HQAQ9meL7+/vzuVUF"
        "Iaj//////nIiI6X3+/j4+Pj9uiobYv7////+Pw9r2ff5/v7++vbRYQ9B/P////5kSKvu+v3////8+9pqD0z8/////vn4/f7+/v//"
        "//v81VwZf////////v7+////////+f28Li/B//////7+/v7///////746oIWcvf+//////7+/v/////+9/2vIEHZ/f7/////////"
        "/////vv9yj8orPr7/v////////////39/tNQI5bu+f7////////////9/v7eVxyF5Pr8/////////////v3+4V4ccuX8+v7/////"
        "//////78/uBkH2Do/vr+///////////++vzdbBtN5/78/v////////////r62XIYROL+/v7+///////////7+tp0DTHQ/v39/v7+"
        "/v7///////vidBc5uP35/Pz8/Pz8+/7////+6YIUDn/0/P////////////////+QHgwrV5KdoqOioqKhqLf3/////iobICYWBAEB"
        "AQEBAQEIIuT////+RR8LDA0ODxAQEBAQEB477f//"
    ),
    "3": (
        "////+v7RZS0mIiQuNJ32+/7///////r8jTIfCAIGBQMSI13L/P///////pQdABB0uby6ni8BBljc//////+7MwNEn+X9/f34wGIJ"
        "Ip7//////2QXLLP6+/f4+Pb+xjMcXv//////ThKB5Pb5/v7++vfTaQ47//////+CYb30+/7////8+t1vD0L////////+//7/////"
        "//v9z1Ycc//////////////9/Pz89/6xHTnD///////+/v7//v/////nhRkfoff//////////f31u19ZVkwYR7jr/f/////////8"
        "++6MAQAAAABW2/76//////////79+MyDe3V3PxNczP3//////////v7//v38/PvFSQxY6////////v7+//78+fn58v2+LCmg////"
        "//////////7+/v77+89bGGL//////////v7///////z73W4PPv//////eEmt8Pr9/////PrWaw88//////9DB1/c+fX9/fz0+slJ"
        "GFr//////3QYHo7s/v7+/v7rhxUlkf//////zEcFLn226/7vu30tAULW///////9qjoGARx5mX4nAwIqnvz///////r9vlwxFwIA"
        "ARQuS6n9+////////v38/MtNFhIVPLb3/Pz+////"
    ),
    "4": (
        "///////////+/v2MLhmH9fz+/////////////v79yDoMCXb0+/7////////////9/fRaEx0GavP7/v///////////fz6thsMKAlp"
        "8vv+//////////77++dPDkE2B2vy+/7//////////fz3mwsxtVMEcPL7/v////////76/NU2F53pUwNz8vv+/////////PvrgA5a"
        "9OlLAnPy+/7///////75+7QdL8v96k4Cc/L7/v///////PrbZxiD+f7rUAJ08vv+//////759JMcUOH9/etRAnTy+/7//////frR"
        "QiWj+/z861ECc/H7/v////767oQeb+H4/v3rUAJ08vv+/////f2zKznE+Pn9+ulPAnPx+fz////+8VsQmPn+/v7+7E8CdPP+/v//"
        "//6gIULE8/P39/XeSANq5PP4////5zgQEiI1Q0VEPScXFxgjTXT////DGAEAAQIDAwMCBRYmEwEOMv///+yhjouNjYyMjIxeJRMp"
        "YJir/////vv5+fr6+vr6+MtAA1rS+fr////9/v7///////787lACd/X6/f////79/f39/fz8/fvoTAJu7fr9////////////////"
        "/etVBnbx+/7////////////////97W4YiPb8/v//"
    ),
    "5": (
        "/////qAuDxgZHx8gICAbUKr////////+fBcGAwYLDgwMDQpHp/////////5lDEibvsDCwsLCwtLq////////+V4Fdej+/v7+/v7+"
        "/v/////////rUAKH9PP4+fn5+fn6/P///////9tBDp/99/v7+/z+/v7/////////wjYir/7+///+/v7+//////////+pKze9/fL1"
        "9fT4/v///////////5kjQMGxMRsbGljS/vr/////////fyIWLxUAAAAEEyWJ9vv///////9pJwUETa+8sFAMACGb/f///////1wT"
        "KYLb/f7+0H0qA0Xb////////soen6v74+Pn9538RLJv////////+/v78+/7+/vb6vT0dbP////////r4+v3//////PrOYRJI////"
        "/////v7+///////8+9tuED3////////////+//////z72GwRP////////15Mr/D7/v//+/rIWBZV////////Jgd73PX4/fzz/Lcu"
        "JHr///////9NGyyt+v7+/v7abAotr////////6IpAEmf0PfrtmgiCF/l////////7XMPAAtOinYeAAZCvPz////////76IAxIAcB"
        "AhQtVrv9+/////////77/ttsGRMWOrX3/Pz/////"
    ),
    "6": (
        "/////fv+wEEtJCUrNV66//3///////3703QrFQMICwcNHnvv/f//////+ttlDQAsoby8u55plfj9///////9ihUbY7/3/f39+ePo"
        "//7//////9U/BmHY/vn4+fj8///+////////gCcmsfr0/v7+/v37/P////////9UFGfU+vv+/v7+/v7//////////y4Iguf7/f//"
        "////////////////JwaN7Pr+/v///v7+/f7///////8jB4br6pVjSk9fYrz7+v7//////yASMWSKob22pEcVLojn+///////HxkP"
        "XLzp/Pz5ynwjFpD4//////8hD0vM/v76+fv+438QONH//////yUGk+z3+/7+/vX7xT0kiv//////JwaT8Pr9////+/rRZBZe////"
        "//8nB4/t+v3////8+91wEEH//////zEJfub7/P////z72W4RP///////URRfzvn7////+/rJWhVR//////97Jhem+fP7/fzy/Lko"
        "InL//////9E7A0rF/v7+/v7aagYoq////////YYTDE+q1/notWQiB1vl///////622gRAA5ZjXQdAQdBu/z///////763oMxIgUA"
        "AhQtWr39/P////////77/eJwGBIWOrb4/P3/////"
    ),
    "7": (
        "//9PLx4eHh8fHyAfHBYPEy2w/////0EiDgwNDQ4NDAsHAAERGqX/////0MnEw8PDw8PCwb2wXwUY2P///////////////////+RN"
        "GJb6//////r5+fn5+fn59/Tldhd57/3////////////////7+qIhWtv5/f////////////////3WQCy7/Pr///////////////7/"
        "+3EQjfb6/v/////////////+/v6kIlzZ/Pz///////////////3+8kYSqfv5/v/////////////8/fOaGGHg/Pv/////////////"
        "//v+7j0LtPb5/f/////////////+/Pe3FjPc/fv+//////////////v95WQNeu/9/P//////////////+v7XNRCm9fz9////////"
        "//////76/b8OGM37/P7//////////////fz1nwcj4/78/v/////////////8/OJ0CULz//z///////////////v81VoNYfb+/f//"
        "////////////+vzRURF2+P79///////////////6/dFNE4H5/v3///////////////r90EgOgfn+/f//////////////+v3RThmK"
        "+v79///////////////7/dZiPZ37/v3/////////"
    ),
    "8": (
        "/////fr0oCgpHyEpQ7z/+f////////380GMjEgIBAQYYK4j6/P///////edkBwEmp769fhcAHZz9///////+uCkIULr8///rkDYH"
        "UfP///////+FHSSs//f49vnpfwNB1P///////2kOSsj2+//+9/qYDDq4////////bg9Ozvv8//74/Z4POr7///////+cIi+v/vz/"
        "/vrzhQBJ5f///////dhGCHf2+/v5/chPD3H9///////9+aUhBVTD//ujNwM+3vz///////79675WBz5WVC4OZtH6/f///////vj/"
        "5lgAAAAAAAmC9/36///////99bpODT92eHdxJRt7z/7///////u5KAtfxv////msMgpb3v//////5jgKc+f89vj49f/ENB5m////"
        "//+oISq+/Pj////99+6ZCi3//////3wRRs/9+v////75+q4IFv//////dQ5Ex/r6/////vj3qQQT//////+JGCPD/fL7/f359O6X"
        "BB3//////7ogDGTX///+///6tTUVLf//////6VIJGF2q1fv5yJpHAB6F///////9uEAHAAhXkotDAwAMaOn///////z9xl81HQUA"
        "AAklMXrp+/////////39/9ldFBEUGXrm/vz+////"
    ),
    "9": (
        "////+/3feyknIiotfeL++/////////z+oj0fCAIGBQcjN5L++v//////+7IxAQpivb++eBAAIZr8///////rWQgvhd3////ookMD"
        "Qtn//////7QxDIHs/Pb49/v4qB0liP//////ZRwzv/r2////+ffWZRFI//////84DGzc+/z////9+uyRDDX//////zMKeuT7/P//"
        "//758Z4KKP//////NAt14Pv8/////vnyoAoo//////9DD1bR+vv////++PGfByT//////3MlH7f98fr6+fX36YYGIP//////wjQF"
        "WtL///////SdKREg///////xbAkTWaG6zr2kdygCFh////////vKVQ0AAChDJwAKS00MIf///////PzQZygkDAMTKHjkpAYj////"
        "/////vz/86VVRXPo/++bCSf//////////////Pj3+f797Y0LMP/////////+/v7/////+/jTYg8//////////vz7/fz7+vjy+6oU"
        "IWv////////+/////v3///69QQEyyf///////vzh3fX+//jDoEUFD4H7///////95ndTg5efiTYCABhv3Pv///////7Ubx8GAQAA"
        "DS45l/H6/v///////v7pjS0UEhIrmvT++/7/////"
    ),
}

SHAPES: Dict[str, bytes] = {digit: base64.b64decode(text) for digit, text in _PACKED.items()}
assert all(len(shape) == WIDTH * HEIGHT for shape in SHAPES.values())
