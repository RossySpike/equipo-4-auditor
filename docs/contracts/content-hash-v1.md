# Acuerdo `content_hash` v1 — AG-AUD ↔ AG-PUB

**Versión:** 1.0  
**Algoritmo:** SHA-256  
**Encoding:** UTF-8, sin normalización Unicode  
**Salida:** 64 caracteres hexadecimales en minúsculas

## Construcción canónica

```text
canonical = asset_url + "\n" + caption + "\n" + ",".join(hashtags)
content_hash = SHA-256(canonical.encode("utf-8")).hexdigest()
```

Reglas:

1. `asset_url` se usa exactamente como llega, sin recortar ni normalizar.
2. `caption` se usa exactamente como llega, sin recortar ni normalizar.
3. Los `hashtags` conservan el orden enviado por AG-COP; el orden es
   significativo y no se reordena ni se deduplica.
4. El separador entre hashtags es una coma sin espacio.
5. La cadena siempre termina con un `\n` después de la lista de hashtags,
   incluso cuando la lista está vacía.
6. No se incluyen espacios, JSON ni metadatos adicionales.

## Vectores de prueba

| Caso | `asset_url` | `caption` | `hashtags` | SHA-256 |
|---|---|---|---|---|
| A | `https://cdn.example.com/posts/liquidacion.jpg` | `¡Este fin de semana tu rutina se renueva! 20% OFF en ropa deportiva. Visita la tienda.` | `["#Deporte","#Oferta","#FinDeSemana"]` | `59926a1669265fc7e93841c07c9b1d03dabf0c7675636effd4fe64450b1f85c3` |
| B | `https://cdn.example.com/posts/foo.jpg` | `Hola` | `[]` | `46c0970acedf2124f72f63569b4f78f3ab085a1b6a04b6678007854756fd0f60` |

Los mismos valores están en `examples/content_hash_vectors.json` y en
`tests/test_signing.py`.

## Firma

```text
content_signature = HMAC-SHA256(key = signing_key, message = content_hash)
```

La firma se serializa como 64 caracteres hexadecimales en minúsculas. AG-PUB
debe recalcular el hash con la fórmula anterior y verificar la firma con la
clave acordada; no debe usar el `content_hash` recibido sin recalcularlo.

## Checklist de acuerdo con AG-PUB

- [ ] AG-PUB confirma la fórmula, el encoding y los separadores.
- [ ] AG-PUB confirma que el orden de hashtags es el enviado por AG-COP.
- [ ] AG-PUB confirma que `content_signature` es HMAC-SHA256 sobre el digest.
- [ ] Ambos equipos validan los vectores A y B.
- [ ] La fórmula queda registrada en el acta del orquestador.
