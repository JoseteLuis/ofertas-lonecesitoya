import os
import re
import sys
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

import programador


API_URL = 'https://creatorsapi.amazon/catalog/v1/searchItems'
TOKEN_URL = os.environ.get(
    'AMAZON_CREATORS_TOKEN_URL',
    'https://api.amazon.co.uk/auth/o2/token'
)
MARKETPLACE = 'www.amazon.es'
RECURSOS = [
    'itemInfo.title',
    'images.primary.large',
    'offersV2.listings.price',
    'offersV2.listings.availability',
    'offersV2.listings.dealDetails'
]
CATEGORIAS_POR_PALABRA = {
    'hogar': ('hogar', 'casa', 'cocina', 'decoracion', 'jardin'),
    'tecnologia': ('tecnologia', 'electronica', 'informatica', 'movil', 'gaming'),
    'deporte': ('deporte', 'fitness', 'gym', 'bicicleta', 'running'),
    'moda': ('moda', 'ropa', 'zapatos', 'fashion'),
    'infantil': ('infantil', 'ninos', 'juguetes', 'bebe')
}


def _obtener_credenciales():
    client_id = os.environ.get('AMAZON_CREATORS_CLIENT_ID', '').strip()
    client_secret = os.environ.get('AMAZON_CREATORS_CLIENT_SECRET', '').strip()
    affiliate_tag = os.environ.get('AFFILIATE_TAG', 'lonecesitoya-21').strip()
    if not client_id or not client_secret:
        raise RuntimeError(
            'Configura los secretos AMAZON_CREATORS_CLIENT_ID y '
            'AMAZON_CREATORS_CLIENT_SECRET en GitHub Actions.'
        )
    if not affiliate_tag:
        raise RuntimeError('Configura AFFILIATE_TAG con tu Partner Tag de Amazon.es.')
    return client_id, client_secret, affiliate_tag


def _obtener_token(client_id, client_secret):
    respuesta = requests.post(
        TOKEN_URL,
        json={
            'grant_type': 'client_credentials',
            'client_id': client_id,
            'client_secret': client_secret,
            'scope': 'creatorsapi::default'
        },
        headers={'Content-Type': 'application/json'},
        timeout=20
    )
    respuesta.raise_for_status()
    datos = respuesta.json()
    token = datos.get('access_token') if isinstance(datos, dict) else None
    if not token:
        raise ValueError('Amazon no devolvió un token de acceso válido.')
    return token


def _buscar(token, affiliate_tag, keywords, min_saving_percent, item_count):
    time.sleep(1)
    respuesta = requests.post(
        API_URL,
        headers={
            'Authorization': 'Bearer ' + token,
            'Content-Type': 'application/json',
            'x-marketplace': MARKETPLACE
        },
        json={
            'keywords': keywords,
            'marketplace': MARKETPLACE,
            'partnerTag': affiliate_tag,
            'searchIndex': 'All',
            'itemCount': item_count,
            'minSavingPercent': min_saving_percent,
            'languagesOfPreference': ['es_ES'],
            'resources': RECURSOS
        },
        timeout=30
    )
    respuesta.raise_for_status()
    datos = respuesta.json()
    if not isinstance(datos, dict):
        raise ValueError('Amazon devolvió una respuesta de búsqueda inesperada.')
    resultado = datos.get('searchResult', {})
    if not isinstance(resultado, dict):
        raise ValueError('Amazon devolvió un resultado de búsqueda no válido.')
    productos = resultado.get('items', [])
    if not isinstance(productos, list):
        raise ValueError('Amazon devolvió una lista de productos no válida.')
    return productos


def _categoria_para_busqueda(keywords):
    texto = unicodedata.normalize('NFKD', keywords.casefold())
    texto = ''.join(caracter for caracter in texto if not unicodedata.combining(caracter))
    for categoria, palabras in CATEGORIAS_POR_PALABRA.items():
        if any(palabra in texto for palabra in palabras):
            return categoria
    return 'hogar'


def convertir_producto(item, keywords):
    if not isinstance(item, dict):
        return None

    asin = item.get('asin', '')
    detalle_url = item.get('detailPageURL', '')
    parsed_url = urlparse(detalle_url)
    if (
        not isinstance(asin, str)
        or not re.fullmatch(r'[A-Z0-9]{10}', asin)
        or parsed_url.scheme != 'https'
        or parsed_url.hostname not in ('amazon.es', 'www.amazon.es')
    ):
        return None

    item_info = item.get('itemInfo') or {}
    title_info = item_info.get('title') or {}
    titulo = title_info.get('displayValue', '').strip()
    if not titulo:
        return None

    listings = (item.get('offersV2') or {}).get('listings') or []
    listings_validos = [
        listing for listing in listings
        if isinstance(listing, dict)
        and (listing.get('availability') or {}).get('type')
        not in ('OUT_OF_STOCK', 'UNAVAILABLE')
        and (listing.get('price') or {}).get('money')
    ]
    if not listings_validos:
        return None
    listings_validos.sort(
        key=lambda listing: not bool(listing.get('isBuyBoxWinner'))
    )
    precio_info = listings_validos[0]['price']['money']
    precio = precio_info.get('displayAmount', '')
    if not precio:
        importe = precio_info.get('amount')
        divisa = precio_info.get('currency', '')
        if importe is not None and divisa:
            precio = str(importe) + ' ' + divisa

    imagenes = item.get('images') or {}
    primaria = imagenes.get('primary') or {}
    imagen_info = primaria.get('large') or primaria.get('medium') or {}
    imagen = imagen_info.get('url', '')

    return {
        'asin': asin,
        'titulo': titulo,
        'precio': precio,
        'url': detalle_url,
        'imagen': imagen,
        'categoria': _categoria_para_busqueda(keywords),
        'desc': (
            'Como asociado de Amazon, obtengo ingresos por las compras adscritas '
            'que cumplen los requisitos.'
        ),
        '_cola_id': str(uuid.uuid4()),
        '_fuente': 'amazon_creators_api',
        '_datos_actualizados': datetime.now(timezone.utc).isoformat()
    }


def _asin_de_producto(producto):
    asin = producto.get('asin')
    if isinstance(asin, str) and re.fullmatch(r'[A-Z0-9]{10}', asin):
        return asin
    url = producto.get('url', '')
    if isinstance(url, str):
        match = re.search(r'/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?:/|$)', url, re.I)
        if match:
            return match.group(1).upper()
    return ''


def _intercalar_productos(grupos):
    intercalados = []
    asins_vistos = set()
    cantidad_maxima = max((len(grupo) for grupo in grupos), default=0)
    for indice in range(cantidad_maxima):
        for grupo in grupos:
            if indice >= len(grupo):
                continue
            producto = grupo[indice]
            if producto['asin'] in asins_vistos:
                continue
            intercalados.append(producto)
            asins_vistos.add(producto['asin'])
    return intercalados


def encolar_productos(productos, max_productos=5, max_cola=12):
    if not productos:
        print('[INFO] Amazon no devolvió ofertas válidas.')
        return 0

    with programador.bloqueo_publicaciones() as adquirido:
        if not adquirido:
            raise RuntimeError(
                'Hay una publicación en curso; vuelve a ejecutar la búsqueda más tarde.'
            )

        def anadir(cola):
            if len(cola) >= max_cola:
                return cola, 0, False
            asins_existentes = {
                asin for asin in (_asin_de_producto(item) for item in cola) if asin
            }
            anadidos = []
            for producto in productos:
                asin = producto['asin']
                if asin in asins_existentes or len(anadidos) >= max_productos:
                    continue
                anadidos.append(producto)
                asins_existentes.add(asin)
            if not anadidos:
                return cola, 0, False
            cola.extend(anadidos)
            return cola, len(anadidos), True

        return programador.actualizar_cola_github(anadir)


def ejecutar():
    client_id, client_secret, affiliate_tag = _obtener_credenciales()
    keywords_env = os.environ.get('AMAZON_SEARCH_KEYWORDS', '').strip()
    keywords_list = [item.strip() for item in keywords_env.split(',') if item.strip()]
    if not keywords_list:
        raise ValueError(
            'Configura la variable de Actions AMAZON_SEARCH_KEYWORDS con una o '
            'varias búsquedas separadas por comas.'
        )

    try:
        min_saving_percent = int(os.environ.get('AMAZON_MIN_SAVING_PERCENT', '20'))
        item_count = int(os.environ.get('AMAZON_ITEM_COUNT', '10'))
        max_productos = int(os.environ.get('AMAZON_MAX_PRODUCTS_PER_RUN', '5'))
    except ValueError as error:
        raise ValueError(
            'AMAZON_MIN_SAVING_PERCENT, AMAZON_ITEM_COUNT y '
            'AMAZON_MAX_PRODUCTS_PER_RUN deben ser números enteros.'
        ) from error
    if not 1 <= min_saving_percent <= 99:
        raise ValueError('AMAZON_MIN_SAVING_PERCENT debe estar entre 1 y 99.')
    if not 1 <= item_count <= 10:
        raise ValueError('AMAZON_ITEM_COUNT debe estar entre 1 y 10.')
    if not 1 <= max_productos <= 10:
        raise ValueError('AMAZON_MAX_PRODUCTS_PER_RUN debe estar entre 1 y 10.')

    token = _obtener_token(client_id, client_secret)
    grupos_candidatos = []
    for keywords in keywords_list:
        candidatos_busqueda = []
        for item in _buscar(
            token, affiliate_tag, keywords, min_saving_percent, item_count
        ):
            producto = convertir_producto(item, keywords)
            if producto:
                candidatos_busqueda.append(producto)
        grupos_candidatos.append(candidatos_busqueda)

    candidatos = _intercalar_productos(grupos_candidatos)
    total = encolar_productos(candidatos, max_productos=max_productos)
    print('[OK] Se añadieron ' + str(total) + ' productos nuevos a la cola.')


if __name__ == '__main__':
    try:
        ejecutar()
    except (requests.RequestException, ValueError, RuntimeError, KeyError) as error:
        print('[ERROR Amazon Creators API] ' + str(error))
        sys.exit(1)
