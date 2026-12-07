# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX-6: seed Resources/translations/FoamCAD_de.ts with the German sample locale.

The German strings are a first pass by the FoamCAD team, not a professional
translation: they exist to prove the language machinery end to end. Run after
``python Gui/i18n_extract.py --update de`` (which keeps what is there); only
entries still unfinished are filled, a human edit in Qt Linguist always wins.
"""
import sys
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import i18n_extract as ex  # noqa: E402

DE = """
File=Datei | Project=Projekt | New Project=Neues Projekt | Open=Öffnen | Save=Speichern | Save As=Speichern unter
Revert=Zurücksetzen | Print=Drucken | Print to PDF=Als PDF drucken | Print Preview=Druckvorschau
Pack and Go=Packen und Weitergeben | Missing References=Fehlende Verweise | Import=Importieren | STEP=STEP
Import DXF=DXF importieren | IGES=IGES | BREP=BREP | STL=STL | OBJ=OBJ | glTF=glTF | Image Underlay=Bildunterlage
Edit Underlay=Unterlage bearbeiten | Export=Exportieren | Revision=Revision | Mark Revision=Revision markieren
Compare Revisions=Revisionen vergleichen | Publish=Veröffentlichen | FoamCAD Options=FoamCAD-Optionen | Help=Hilfe
Quick Start=Schnellstart | Find Command=Befehl suchen | Keyboard Shortcuts=Tastenkürzel | Check for Updates=Nach Updates suchen
Design=Konstruktion | Editing=Bearbeiten | Paste=Einfügen | Cut=Ausschneiden | Copy=Kopieren | Undo=Rückgängig | Redo=Wiederholen
Delete=Löschen | Delete with Operands=Mit Operanden löschen | Recompute=Neu berechnen | Select All=Alles auswählen
Mode & History=Modus & Verlauf | Section=Schnitt | 3D Mode=3D-Modus | Model Workflow=Modell-Workflow
Feature Browser=Feature-Browser | Edit Stack=Bearbeitungsstapel | Suppress=Unterdrücken | Roll Back to Here=Bis hierher zurückrollen
Roll Forward=Vorwärts rollen | Suppress Feature=Feature unterdrücken | Unsuppress Feature=Feature einblenden
Roll Back to Before Here=Bis vor hier zurückrollen | Insert Feature Here=Feature hier einfügen
Move Edit Earlier=Bearbeitung nach vorn | Move Edit Later=Bearbeitung nach hinten | Fix Feature=Feature reparieren
Edit=Bearbeiten | Select=Auswählen | Tangent Chain=Tangentenkette | Coplanar=Koplanar | Same Radius=Gleicher Radius
Holes=Bohrungen | By Rule=Nach Regel | Pull=Ziehen | Pull Radius=Radius ziehen | Pull Up To=Ziehen bis | Pull Sketch Region=Skizzenbereich ziehen
Round Edge=Kante runden | Conical Pull=Konisch ziehen | Revolve Pull=Rotierend ziehen | Sweep Pull=Entlang Pfad ziehen
Move=Verschieben | Move with Relations=Mit Beziehungen verschieben | Move Body=Körper verschieben
Move Component=Komponente verschieben | Fill=Füllen | Patch Loop=Schleife flicken | Fill Holes=Löcher füllen
Fill Round=Rundung füllen | Intersect & Adjust=Schneiden & Anpassen | Combine=Kombinieren | Subtract=Subtrahieren
Intersect=Schneiden | Split Body=Körper teilen | Split Face=Fläche teilen | Imprint=Abdruck | Replace=Ersetzen
Replace NURBS=NURBS ersetzen | Offset Face=Fläche versetzen | Create=Erstellen | Box=Quader | Cylinder=Zylinder
Exact=Exakt | Pad=Aufsatz | Pocket=Tasche | Revolve=Drehen | Sweep=Austragen | Loft=Ausformen | Hole=Bohrung | Datum=Bezug
Move/Rotate Datum=Bezug verschieben/drehen | Mean Plane=Mittelebene | Bounding Box Datums=Hüllquader-Bezüge
Dress-Up=Detaillierung | Fillet=Verrundung | Chamfer=Fase | Draft=Entformungsschräge | Shell=Schale | Mirror=Spiegeln
Pattern=Muster | Circular Pattern=Kreismuster | Driven Pattern=Gesteuertes Muster | Sketch=Skizze | New Sketch=Neue Skizze
Sketch at Station=Skizze an Station | Export DXF=DXF exportieren | Edit Sketch=Skizze bearbeiten
Hold Rebuild=Neuaufbau anhalten | Attach=Anheften | Reorient=Neu ausrichten | Validate=Prüfen | Merge=Zusammenführen
Mirror Sketch=Skizze spiegeln | View Sketch=Skizze ansehen | View Section=Schnitt ansehen | Grid=Raster | Snap=Fangen
Leave Sketch=Skizze verlassen | Extrude Region=Bereich extrudieren | Draw=Zeichnen | Line=Linie | Rectangle=Rechteck
Center Rectangle=Mittelpunktrechteck | Oblong=Langloch | 3-Point Rectangle=Rechteck (3 Punkte)
Center 3-Point Rectangle=Mittelpunktrechteck (3 Punkte) | Circle=Kreis | Ellipse=Ellipse | Arc of Ellipse=Ellipsenbogen
Arc=Bogen | Spline=Spline | Interpolated Spline=Interpolierter Spline | Closed Interpolated Spline=Geschlossener interpolierter Spline
Closed Spline=Geschlossener Spline | Point=Punkt | Slot=Nut | Arc Slot=Bogennut | Polygon=Polygon
Sketch Fillet=Skizzenverrundung | Sketch Chamfer=Skizzenfase | Trim=Stutzen | Extend=Verlängern | Split=Teilen | Offset=Versatz
External=Extern | Construction=Konstruktion | Sized Rectangle=Rechteck mit Maßen | Modify=Ändern | Rotate=Drehen
Scale=Skalieren | Array=Feld | Text=Text | Constrain=Bedingungen | Dimension=Bemaßung | Distance=Abstand
Horizontal Dist.=Horizontaler Abst. | Vertical Dist.=Vertikaler Abst. | Radius=Radius | Angle=Winkel | Coincident=Deckungsgleich
Horizontal=Horizontal | Vertical=Vertikal | Parallel=Parallel | Perpendicular=Senkrecht | Tangent=Tangential | Equal=Gleich
Symmetric=Symmetrisch | Point on Object=Punkt auf Objekt | Lock=Sperren | Driving/Reference=Treibend/Referenz
Surface=Fläche | Curves=Kurven | Polyline=Polylinie | Helix=Helix | Iso Curve=Isokurve | Curve Intersect=Kurvenschnitt
Stations=Stationen | Blend Curve=Übergangskurve | Composite Curve=Verbundkurve | Curve from File=Kurve aus Datei
3D Sketch=3D-Skizze | Surfaces=Flächen | Surface Fill=Flächenfüllung | Network=Netz | Blend Surface=Übergangsfläche | Sew=Vernähen
Edit Curve=Kurve bearbeiten | Style Spline=Style-Spline | Edit 3D Sketch=3D-Skizze bearbeiten | Edit Surface=Fläche bearbeiten
Extend Surface=Fläche verlängern | Trim Surface=Fläche stutzen | Offset Surface=Fläche versetzen | Thicken=Verdicken
Match=Anpassen | Analyse=Analysieren | Curve Analysis=Kurvenanalyse | Curvature=Krümmung | Continuity=Stetigkeit
Quality Report=Qualitätsbericht | Deviation=Abweichung | Zebra Stripes=Zebrastreifen | Curvature Map=Krümmungskarte
Draft Analysis=Entformungsanalyse | Compare Bodies=Körper vergleichen | Display=Anzeige | Orient=Ausrichten
Isometric=Isometrisch | Dimetric=Dimetrisch | Trimetric=Trimetrisch | Front=Vorne | Top=Oben | Right=Rechts | Rear=Hinten
Bottom=Unten | Left=Links | Zoom Extents=Alles zoomen | Zoom Selection=Auswahl zoomen | Align to Selection=An Auswahl ausrichten
Home=Start | Named Views=Benannte Ansichten | Save View=Ansicht speichern | Perspective=Perspektive | Orthographic=Orthogonal
Spin=Drehen | Zoom In=Vergrößern | Zoom Out=Verkleinern | Box Zoom=Rahmen zoomen | Style=Darstellung | Shaded=Schattiert
Flat Lines=Flache Linien | Wireframe=Drahtmodell | Hidden Line=Verdeckte Linien | No Shading=Ohne Schattierung | Points=Punkte
As Is=Unverändert | Translucent=Transparent | Show=Anzeigen | Axes=Achsen | Section View=Schnittansicht
Section Planes=Schnittebenen | Show All=Alle anzeigen | Hide=Ausblenden | Isolate=Isolieren | Exit Isolation=Isolierung beenden
Select Visible=Sichtbare auswählen | Appearance=Erscheinungsbild | Random Color=Zufallsfarbe | Bounding Box=Hüllquader
Capture=Aufnahme | Turntable=Drehteller | Screenshot=Bildschirmfoto | Region Display=Bereichsanzeige
Color by Region=Nach Bereich färben | Show Unassigned=Nicht zugewiesene anzeigen | Isolate Domain=Gebiet isolieren
Interface X-Ray=Schnittstellen-Röntgen | Panels=Bereiche | Structure=Struktur | Options=Optionen | Properties=Eigenschaften
Report View=Berichtsansicht | Selection View=Auswahlansicht | Assembly=Baugruppe | Component=Komponente
Make Component=Komponente erstellen | Place Component=Komponente platzieren | Activate=Aktivieren
Bill of Materials=Stückliste | Instances=Instanzen | Insert part=Teil einfügen | Paste linked=Verknüpft einfügen
Paste independent=Unabhängig einfügen | Duplicate instance=Instanz duplizieren | Make independent copy=Unabhängige Kopie erstellen
Component pattern=Komponentenmuster | Replace component=Komponente ersetzen | Move to assembly=In Baugruppe verschieben
Rename=Umbenennen | Delete occurrence=Vorkommen löschen | Exit isolation=Isolierung beenden | Assembly actions=Baugruppenaktionen
New Assembly=Neue Baugruppe | Ground=Fixieren | Mate=Verbindung | Create joint=Gelenk erstellen | Edit joint=Gelenk bearbeiten
Repair joint references=Gelenkverweise reparieren | Remove joint=Gelenk entfernen | Joint diagnostics=Gelenkdiagnose | Solve=Lösen
Assembly interference=Baugruppenkollision | BOM table=Stücklistentabelle | Motion=Bewegung | Part properties=Teileeigenschaften
Export STEP / BOM=STEP/Stückliste exportieren | In context=Im Kontext | Edit in Context=Im Kontext bearbeiten
Exit context=Kontext verlassen | Reference sibling face=Nachbarfläche referenzieren | Update references=Verweise aktualisieren
Context references=Kontextverweise | Configurations=Konfigurationen | Save configuration=Konfiguration speichern
Apply configuration=Konfiguration anwenden | Delete configuration=Konfiguration löschen | Explode=Explosionsansicht
Explode steps=Explosionsschritte | Explode lines=Explosionslinien | Large assemblies=Große Baugruppen | Lightweight=Leichtgewichtig
Suppress component=Komponente unterdrücken | Large-assembly mode=Großbaugruppen-Modus | Measure=Messen | Inspect=Prüfen
Mass Properties=Masseeigenschaften | Units Calculator=Einheitenrechner | Quality=Qualität | Check Geometry=Geometrie prüfen
Faults=Fehler | Interference=Kollision | Clearance=Spiel | Wall Thickness=Wandstärke | Surface Quality=Oberflächenqualität
Queries=Abfragen | Inspect Dock=Prüfbereich | Inventory=Bestand | Dependencies=Abhängigkeiten | Current Selection=Aktuelle Auswahl
Semantic Regions=Semantische Bereiche | Validation=Validierung | Publication Status=Veröffentlichungsstatus
Drawing=Zeichnung | New Drawing Sheet=Neues Zeichenblatt | Base View=Grundansicht | Projected View=Projizierte Ansicht
Drawing Dimension=Zeichnungsbemaßung | Export PDF=PDF exportieren | Detail View=Detailansicht | Balloon=Positionsnummer
Sheet=Blatt | Make Drawing=Zeichnung erstellen | Rename Sheet=Blatt umbenennen
Refresh Drawing=Zeichnung aktualisieren | Delete Drawing Objects=Zeichnungsobjekte löschen | Views=Ansichten
Broken View=Unterbrochene Ansicht | Auxiliary View=Hilfsansicht | Crop View=Ansicht beschneiden | Auto Dimension=Automatisch bemaßen
Hole/Chamfer Callout=Bohrungs-/Fasenangabe | Baseline / Chain / Ordinate=Basis / Kette / Ordinate
Import Model Dimensions=Modellbemaßung importieren | Resolve Dimension=Bemaßung auflösen | Annotate=Beschriften | Note=Notiz
Surface Finish=Oberflächengüte | Weld Symbol=Schweißsymbol | Centre Mark=Mittelpunktmarke | Centre Line=Mittellinie
Cosmetic Thread=Kosmetisches Gewinde | GD&T Frame=GD&T-Rahmen | Datum Feature=Bezugselement | Hatch=Schraffur | Tables=Tabellen
Revision Table=Revisionstabelle | Output=Ausgabe | Print to Scale=Maßstäblich drucken | Export SVG=SVG exportieren
Export DWG=DWG exportieren | Drafting=Zeichnen 2D | Arc by 3 Points=Bogen durch 3 Punkte | B-spline=B-Spline
Trim / Extend=Stutzen / Verlängern | Stretch=Strecken | Join=Verbinden | Clone=Klonen | Polar Array=Polares Feld
Upgrade=Hochstufen | Downgrade=Herabstufen | Edit Points=Punkte bearbeiten | Annotation Style=Beschriftungsstil
Layers=Ebenen | New Layer=Neue Ebene | Layer Manager=Ebenenmanager | Add to Layer=Zur Ebene hinzufügen
Construction Mode=Konstruktionsmodus | Snap Lock=Fangsperre | Angle Snap=Winkelfang | Extension Snap=Verlängerungsfang
Parallel Snap=Parallelfang | Special Snap=Spezialfang | Dimension Snap=Bemaßungsfang | Working Plane Snap=Arbeitsebenenfang
Endpoint=Endpunkt | Midpoint=Mittelpunkt | Center=Zentrum | Intersection=Schnittpunkt | Nearest=Nächster | Ortho=Orthogonal
Grid Snap=Rasterfang | Show Grid=Raster anzeigen | Working Plane=Arbeitsebene | Sketch Bridge=Skizzenbrücke
Draft to Sketch=Zeichnung zu Skizze | Sketch to Draft=Skizze zu Zeichnung | BIM=BIM | Building=Gebäude | Level=Geschoss | Site=Grundstück
Levels & Views=Geschosse & Ansichten | Grids=Raster | Axis=Achse | Axis System=Achsensystem | Elements=Elemente | Wall=Wand
Column=Stütze | Beam=Träger | Slab=Decke | Roof=Dach | Stairs=Treppe | Window=Fenster | Door=Tür | Spaces=Räume | Space=Raum
Section Plane=Schnittebene | IFC=IFC | IFC Import=IFC importieren | IFC Export=IFC exportieren | Auto-Classify=Automatisch klassifizieren
Classification=Klassifizierung | IFC Properties=IFC-Eigenschaften | IFC Elements=IFC-Elemente | Repair=Reparieren | Check=Prüfen
Free Edges=Freie Kanten | Import Report=Importbericht | Fix=Beheben | Fix All=Alle beheben | Advanced=Erweitert | Stitch=Nähen
Heal=Heilen | Missing Faces=Fehlende Flächen | Small Faces=Kleine Flächen | Fix Orientation=Orientierung beheben
Duplicates=Duplikate | Extra Edges=Zusätzliche Kanten | Inexact Edges=Ungenaue Kanten | Simplify=Vereinfachen
Merge Faces=Flächen zusammenführen | Mesh to Solid=Netz zu Volumenkörper | Prepare=Vorbereiten | Domain=Gebiet
Volume Extract=Volumen extrahieren | Enclosure=Hüllraum | Cylindrical Enclosure=Zylindrischer Hüllraum
Spherical Enclosure=Kugelförmiger Hüllraum | Custom Enclosure=Benutzerdefinierter Hüllraum | Detect Openings=Öffnungen erkennen
Cap Openings=Öffnungen schließen | Subtract Obstacle=Hindernis abziehen | CFD Regions=CFD-Bereiche
Rotating Region=Rotierender Bereich | Porous Region=Poröser Bereich | Refinement Volume=Verfeinerungsvolumen
CHT Contact=CHT-Kontakt | Interface Report=Schnittstellenbericht | Share Topology=Topologie teilen
Baffle/Membrane=Leitblech/Membran | Overset Volume=Überlappungsvolumen | Domain Cuts=Gebietsschnitte
Symmetry Cut=Symmetrieschnitt | Periodic Sector=Periodischer Sektor | Midsurface=Mittelfläche | Auto-Prep=Automatisch vorbereiten
Protect Faces=Flächen schützen | Wrap Envelope=Hülle umschließen | Defeature=Entdetaillieren
Remove Selected Rounds=Gewählte Rundungen entfernen | Remove Selected Holes=Gewählte Bohrungen entfernen
Remove Selected Faces=Gewählte Flächen entfernen | Regions=Bereiche | Name=Benennen | Name Surface=Fläche benennen
Name Volume=Volumen benennen | Save Selection=Auswahl speichern | Boundaries & Zones=Ränder & Zonen
Interface Pair=Schnittstellenpaar | Periodic Pair=Periodisches Paar | Boundary Group=Randgruppe
Cell-Zone Intent=Zellzonen-Absicht | Face-Zone Intent=Flächenzonen-Absicht | Automate=Automatisieren
Suggest Names=Namen vorschlagen | Selection Rules=Auswahlregeln | Evaluate Rule=Regel auswerten | Bulk Rename=Massenumbenennung
Suggest Groups=Gruppen vorschlagen | Split Region=Bereich teilen | Merge Regions=Bereiche zusammenführen
Rename Export=Exportnamen ändern | Detect Overlap=Überlappung erkennen | Find Unassigned=Nicht zugewiesene finden
Validate Names=Namen prüfen | Review List=Prüfliste | Remap Names=Namen neu zuordnen | Check References=Verweise prüfen
Regions Panel=Bereichsfenster | Parameters=Parameter | Define & Bind=Definieren & Binden
Register Parameter=Parameter registrieren | Edit Definition=Definition bearbeiten | Unregister=Abmelden
Bind Property=Eigenschaft binden | Bind Constraint=Bedingung binden | Bind Alias=Alias binden
Bind Direct Edit=Direkte Bearbeitung binden | Set Value=Wert setzen | Variants & Studies=Varianten & Studien
Generate Variant=Variante erzeugen | Compare Variants=Varianten vergleichen | Run Study=Studie ausführen
Study Contract=Studienvertrag | Parameters Panel=Parameterfenster | Add=Hinzufügen | Master Layout=Master-Layout
Use Master=Master verwenden | Unpublish=Veröffentlichung aufheben | Update=Aktualisieren | Update Mode=Aktualisierungsmodus
Where Used=Verwendung | Spreadsheet=Tabellenblatt | New Sheet=Neues Blatt | Set Alias=Alias setzen | Import CSV=CSV importieren
Export CSV=CSV exportieren | Validate Package=Paket prüfen | Package=Paket | Revision Summary=Revisionsübersicht
Exact Geometry=Exakte Geometrie | Tessellation=Tessellierung | Manifest=Manifest
Validate & Export Package=Paket prüfen & exportieren | CFD Geometry=CFD-Geometrie | Publish Panel=Veröffentlichungsfenster
FoamCAD Workbenches=FoamCAD-Arbeitsbereiche | Part Design=Part Design | Sketcher=Sketcher | Part=Part | Developer=Entwickler
Python Console=Python-Konsole | Job Status=Auftragsstatus | Run Macro=Makro ausführen | Execute Directly=Direkt ausführen
Record Macro=Makro aufzeichnen | Scene Inspector=Szeneninspektor | Dependency Graph=Abhängigkeitsgraph
Parameter Editor=Parametereditor | Governance=Governance | Capability Registry=Funktionsregister
Start Agent Session=Agentensitzung starten | UI Mode=Oberflächenmodus | Customize=Anpassen | What's This=Was ist das?
Interface mode=Oberflächenmodus | Ribbon tools=Ribbon-Werkzeuge | Start with the ribbon minimised=Mit minimiertem Ribbon starten
Keep the Tasks panel open after editing=Aufgabenbereich nach dem Bearbeiten offen halten
Show idle modelling suggestions=Modellierungsvorschläge im Leerlauf anzeigen | Accessibility=Barrierefreiheit
Check for updates (off by default)=Nach Updates suchen (standardmäßig aus) | Update feed address=Adresse des Update-Feeds
Single-key tool shortcuts in the 3D view=Einzeltasten-Kürzel für Werkzeuge in der 3D-Ansicht
FoamCAD right-click menu in the 3D view=FoamCAD-Kontextmenü in der 3D-Ansicht | Show tool guides=Werkzeughilfen anzeigen
Show the distance ruler=Abstandslineal anzeigen | Save recovery copies=Wiederherstellungskopien speichern
Recovery interval (minutes)=Wiederherstellungsintervall (Minuten) | Recovery copies kept per document=Wiederherstellungskopien pro Dokument
Compute large previews in the background=Große Vorschauen im Hintergrund berechnen
Background preview from (faces)=Hintergrundvorschau ab (Flächen) | Allow agent sessions automatically=Agentensitzungen automatisch erlauben
Remove app-data checkpoints after the first save=Prüfpunkte im Anwendungsordner nach dem ersten Speichern entfernen
Disabled extensions=Deaktivierte Erweiterungen | Crash dumps kept=Aufbewahrte Absturzberichte | Follow FoamCAD=FoamCAD folgen
Language of FoamCAD's ribbon, panels and this page; applied at once=Sprache von Ribbon, Bereichen und dieser Seite in FoamCAD; wird sofort angewendet
Language=Sprache | Crash dumps folder=Ordner für Absturzberichte | More design tools=Weitere Konstruktionswerkzeuge
"""


def table():
    out = {}
    for chunk in DE.replace("\n", " | ").split(" | "):
        chunk = chunk.strip()
        if chunk and "=" in chunk:
            source, text = chunk.split("=", 1)
            out[source.strip()] = text.strip()
    return out


def split_suffix(source):
    """('Open...', ) -> ('Open', '...'): an ellipsis (or its mangled form) is kept as it was."""
    base = source.rstrip("….� ")
    return base, source[len(base):]


def main():
    german = table()
    path = ex.TRANSLATIONS / "FoamCAD_de.ts"
    existing = ex.read_ts(path, include_obsolete=True) if path.is_file() else {}
    messages = ex.collect_messages()
    for key in messages:
        if existing.get(key):
            continue
        source = key[1]
        base, suffix = (source, "") if source in german else split_suffix(source)
        if base in german:
            existing[key] = german[base] + suffix
    ex.write_ts(path, "de", messages, existing)
    have = ex.read_ts(path)
    done = sum(1 for text in have.values() if text)
    print(f"{path}: {len(have)} sources, {done} translated, {len(have) - done} unfinished")
    for key, text in have.items():
        if not text:
            print("  unfinished:", key[1])


if __name__ == "__main__":
    main()
