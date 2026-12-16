### Lisätty

- Päivitysilmoitus näyttää huomautuksensa käyttöliittymän kielellä.
- Vaihda ääni tarjoaa mitä tahansa soitinta: sävelkorkeudellinen raita voi saada minkä tahansa sävelkorkeudellisen soittimen, ryhmiteltynä perheittäin, kun taas sävelkorkeudeton lyömäsoitin tarjoaa vain rumpusettejä.
- Seuraavaksi-toiminnolla on yksi ohjain näkymän palkissa, Ei ennakkomerkkiä, Häivytys tai Rengas, ja säädettävä ikkuna 0,25 sekunnista 2 sekuntiin (oletuksena 0,5 s), joka määrää, kuinka kauan ennen nuottia sen merkki näkyy.

### Muutettu

- Tekoälymoottorin päivitys kertoo, mitä se tekee joka vaiheessa: liikkuva vaihepalkki, todellinen eteneminen, kulunut aika ja yksinkertaisin sanoin kirjoitettu rivi jokaisesta vaiheesta.
- Seuraavaksi-merkit ovat terävät, lyhyet renkaat, jotka sulkeutuvat vain seuraavan iskun ympärille, ja ne näkyvät vain soitinpiirroksissa (koskettimet, rumpusetti, kielet ja puhaltimet); rulla- ja putoavien nuottien näkymät eivät enää muutu niiden mukana.
- Kaksi spektrogrammivaihetta ovat nimeltään "koko miksaus" ja "erotetut raidat", ja jälkimmäinen laskee valmiit raidat.

### Korjattu

- Jokainen lopullinen raita saa spektrogramminsa tarkkojen erotusten jälkeen ja käsin tehdyn jaon jälkeen, ja vaihe näkyy keskeneräisenä siihen asti.
- "suorittimella (hitaampi)" näkyy vain, kun näytönohjaimelle tarkoitettu vaihe ajetaan suorittimella; vaiheet, jotka on tarkoitettu ajettavaksi suorittimella, sanovat vain "suorittimella".
- Seuraavaksi-toiminnon kytkeminen tai S:n tai M:n painaminen rumpunäkymässä ei enää jumita, eikä näkymä enää hyppää.
- Moottorin tarkistus pysäyttää käynnistämänsä prosessit, kun aika loppuu, ja tarkistuksen läpäisemätön näytönohjain ilmoitetaan ennen kuin päivitys siirtyy suorittimelle.
