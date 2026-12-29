import os
from datetime import datetime

import pytz

import programador


ZONA_HORARIA = pytz.timezone('Europe/Madrid')

def ejecutar():
    ahora = datetime.now(ZONA_HORARIA)
    publicar_ahora = os.environ.get('PUBLICAR_AHORA', '').lower() == 'true'
    if publicar_ahora:
        print('[INFO] Se ha solicitado una publicación manual inmediata.')
    else:
        ultimo_horario = programador.leer_estado_publicacion().get('ultimo_horario', '')
        horarios_vencidos = []

        for hora in programador.HORAS_PUBLICACION:
            hora_objetivo = ZONA_HORARIA.localize(
                datetime.strptime(ahora.strftime('%Y-%m-%d') + ' ' + hora, '%Y-%m-%d %H:%M')
            )
            identificador = hora_objetivo.strftime('%Y-%m-%d %H:%M')
            if hora_objetivo <= ahora and identificador > ultimo_horario:
                horarios_vencidos.append(identificador)

        if not horarios_vencidos:
            print('[INFO] No hay una franja nueva pendiente.')
            return
        horario = horarios_vencidos[0]

    if not os.environ.get('BOT_TOKEN') or not os.environ.get('CHAT_ID'):
        raise RuntimeError('Configura los secretos BOT_TOKEN y CHAT_ID en GitHub Actions.')

    if publicar_ahora:
        resultado = programador.publicar_extra()
    else:
        resultado = programador.procesar_franja(horario)
    if resultado is False:
        raise RuntimeError(
            'No se completo la publicación en todos los canales habilitados. '
            'El producto permanece en la cola y se reintentará sin repetir '
            'los canales que ya publicaron.'
        )
    if resultado is None:
        print('[INFO] No se publicó en esta ejecución; consulta los mensajes anteriores para conocer el motivo.')


if __name__ == '__main__':
    ejecutar()
