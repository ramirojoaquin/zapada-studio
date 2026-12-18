### Hozzáadva

- A kotta exportálása mostantól MusicXML (tömörített) és MIDI fájlt is ír. A MIDI az exportált kottából készül, így az ütemek, a tempó, az ütemmutatók és a hangszerek egyeznek, szólamonként egy sávval, a már lejátszott ismétlésekkel, záróhelyekkel, D.C.-vel és D.S.-sel és a dinamika hangerejével. Azt is tartalmazza, amit a MIDI ki tud fejezni: a glissandókat pitch bendként (a valódi csúszási görbét követve, ha a műnek van ilyen), a szöveget, az akkordjeleket, a staccatót, az akcentusokat, a dinamikát és az ívelést előadásként. Az exportálás párbeszédablakának minden formátuma és a MIDI exportálása ablak egy sorban elmondja, mire jó, és mit nem kap vissza egy kottaszerkesztő egy MIDI-ből (nem alakítja vissza jelekké).

### Javítva

- A Sibelius mostantól megnyitja az exportált MusicXML-t: korábban "újabb verzióként" elutasította. Az export most MusicXML 3.0-t használ, a könyvtárkártya MusicXML exportálása parancsából is.
- A gitár, a mandolin, a basszus, a nagybőgő, a szintetizátor és a fafúvósok, amelyek Windowson és macOS-en némák voltak, ha a hangok mappájának útvonalában szóköz volt (például "Zapada Studio" vagy szóközt tartalmazó felhasználónév), most megszólalnak, a némán maradt sávokat pedig magától újra elkészíti.
