### Lisätty

- Glissandot ja liu'ut tunnistetaan niiden soitinten stemmoista, jotka voivat liukua (jousisoittimet, laulu, pasuunat, klarinetit, saksofonit, nauhaton basso, huuliharppu): ne tallennetaan nuottien kanssa, ne soivat pitch bendinä soitinäänillä ja viedyssä MIDI:ssä, ja ne piirretään todellisena sävelkorkeuskäyränä rullissa, liukuvana sormena kielillä ja glissandoviivana nuotinnoksessa.
- Moniraidan raitojen otsikkosarakkeen leveyttä voi muuttaa vetämällä sen kahvasta (kaksoisnapsautus palauttaa) ja se muistaa leveytensä.

### Muutettu

- Raitaa, jota malli ei kuule omana soittimenaan eikä sen perheenä (bandoneon kosketinsoittimien joukossa), ei enää nimetä äänettömästi perheen mukaan: se kysyy "Haitari vai bandoneon?" tai muun soittimen kohdalla, mikä lähimmistä se on. Soitinluokittelija arvioi nyt myös ensimmäisen erottelun 6 raitaa, ja kontrabassona kuultu basso litteroidaan kontrabassona, ellet valitse toista soitinta. Kun luokittelija kuulee eri soittimen kuin ensimmäisen kierroksen raidan nimi sanoo (pianoraita, joka on bandoneon), Raidat-paneeli kysyy, mikä soitin se on, ja vastaus nimeää raidan ja määrää, miten se litteroidaan ja näytetään. Käsittele uudelleen lisää nimeämisen vanhempiin teoksiin.
- Jokainen stemma litteroidaan nyt kaikilla soittimelleen sopivilla moottoreilla, ja se säilytetään, jonka nuotit vastaavat parhaiten raidan omaa ääntä: viulu, jonka YourMT3-nuotit kattoivat puolet melodiasta, saa nyt moottorin, joka kattaa sen. Moottori-valikko näyttää automaattisen valinnan ensin ("Automaattinen: Basic Pitch") ja kunkin moottorin pistemäärän työkaluvihjeessä; nimellä valittu moottori pysyy, kun stemma litteroidaan uudelleen. Korkeampi herkkyys laskee nyt myös moottorien omia kynnyksiä (Basic Pitch ja SwiftF0), joten se todella löytää enemmän nuotteja.
- Pianoraita, joka kuullaan tai ilmoitetaan toisena soittimena (bandoneonina), litteroidaan kyseisen soittimen moottoreilla pianomallin sijaan.
- Synteettinen laulu-ääni siirtyi tuontiikkunasta laululaidan Vaihda ääni -valikkoon, jossa se valitaan, kun teos on käsitelty.

### Korjattu

- Pitkä nuotti, jonka litterointi katkaisi useiksi samoiksi nuoteiksi (yleistä Basic Pitchillä viululla ja bandoneonilla), tulee nyt yhtenä nuottina, kun raidan ääni ei näytä uutta iskua katkaisukohdassa; oikeat toistetut nuotit (uusi jousenveto, uudelleen artikuloitu sävel) pysyvät erillään, ja kaikki näkymät jättävät pienen raon 2 samansävyisen toistetun nuotin väliin, ettei ne koskaan näytä yhdeltä.
- Vaihe, joka epäonnistuu levyn täyttymisen tai kiintiön ylittymisen vuoksi, kertoo nyt siitä ja missä kansiossa, ja sen voi yrittää uudelleen tilan vapauttamisen jälkeen odottamattoman virheen sijaan.
- Vaiheet eivät enää epäonnistu, kun järjestelmän väliaikaiskansio on täynnä tai yli kiintiönsä: ne käyttävät omaa väliaikaiskansiota levyllä, joka poistetaan vaiheen päättyessä.
- Tuleva nuotti näkyy kaikissa soitinpiirroksissa vain sulkeutuvana renkaana ja vain ennakointi-ikkunassaan: kielet eivät enää piirrä seuraavia nuotteja kiinteinä pisteinä sormituksineen, eivätkä puhallin-, bandoneon- ja haitaripaneelit enää esikatsele seuraavaa askelta, eivät edes asetuksella Ei ennakkomerkkiä. Puhallinpaneeleihin tulee renkaat läppiin, venttiileihin, vetoon ja huuliharpun reikiin.
- Raitojen nimet moniraidan otsikoissa eivät enää leikkaudu, kun rivillä on tilaa (tiivis kaista puristi nimen muutamaan kirjaimeen), ja nimi, joka ei mahdu, näkyy kokonaan työkaluvihjeessä.
