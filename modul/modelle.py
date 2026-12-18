"""Datenmodell der BasisAppSchnittstelle nach Abb. 2 und 3 (für die automatisch erzeugte Schnittstellenbeschreibung).

Die Anfragen prüft das Modul selbst in den Aktionen 2.1 und 3.1, damit jeder Fehler als Hinweis zur Korrektur
an die Basis-App geht. Die Modelle beschreiben die Felder für /docs. JSON-Schlüssel ohne Umlaute, sonst wie im
Fachklassenmodell. Technische Ergänzung: id des Restaurants (Zielrestaurant der Weganfrage).
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Standort(BaseModel):
    breitengrad: float = Field(ge=-90, le=90)
    laengengrad: float = Field(ge=-180, le=180)


class Blickfeld(BaseModel):
    blickrichtungInGrad: float = Field(ge=0, lt=360)
    oeffnungswinkelInGrad: float = Field(gt=0, le=360)
    reichweiteInMetern: float = Field(gt=0)


class Geldbetrag(BaseModel):
    betragInEuro: float = Field(ge=0)


class Filterkriterien(BaseModel):
    mindestpreis: Geldbetrag | None = None
    hoechstpreis: Geldbetrag | None = None
    gewuenschteErnaehrungsart: list[str] = []
    ausgeschlossenesAllergen: list[str] = []
    bevorzugteZutat: list[str] = []
    abgelehnteZutat: list[str] = []
    bevorzugteKategorie: list[str] = []
    abgelehnteKategorie: list[str] = []


class Suchanfrage(BaseModel):
    standort: Standort
    blickfeld: Blickfeld
    filterkriterien: Filterkriterien | None = None


class Essensangebot(BaseModel):
    id: int
    bezeichnung: str
    preis: Geldbetrag | None = None
    pruefhinweis: str | None = None
    enthaltenesAllergen: list[str]
    zutreffendeErnaehrungsart: list[str]
    enthalteneZutat: list[str]
    angebotskategorie: list[str]


class Restaurant(BaseModel):
    id: int
    name: str
    standort: Standort
    datenquelle: str
    letzteAktualisierung: str
    aktualitaetshinweis: str | None = None
    kuechenrichtung: list[str]
    passendesAngebot: list[Essensangebot]


class Suchergebnis(BaseModel):
    passendesRestaurant: list[Restaurant]
    anpassungsvorschlag: str | None = None


class Fortbewegungsart(str, Enum):
    zuFuss = "zuFuss"
    fahrrad = "fahrrad"
    auto = "auto"
    oeffentlicheVerkehrsmittel = "oeffentlicheVerkehrsmittel"


class Weganfrage(BaseModel):
    startstandort: Standort
    zielrestaurant: int
    fortbewegungsart: Fortbewegungsart


class Wegabschnitt(BaseModel):
    fortbewegungsart: Fortbewegungsart
    verlauf: list[Standort] = Field(min_length=2)
    linie: str | None = None
    abfahrtszeit: str | None = None


class Wegdaten(BaseModel):
    wegabschnitt: list[Wegabschnitt] = Field(min_length=1)


class Hinweis(BaseModel):
    hinweis: str
