"""dxf2pdf - esporta in PDF A4/A3 le pagine di schemi DXF disegnati nel model space."""
from .core import (Opzioni, Pagina, analizza, carica_font, componi_pdf, converti, ordina,
                   scegli_pagine, trova_cornici)

__version__ = "1.1.0"
