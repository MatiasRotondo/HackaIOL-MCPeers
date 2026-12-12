@id("lecturas")
@reason("Consultar no mueve plata.")
permit(principal, action == Action::"read", resource);

@id("ordenes")
@reason("Las órdenes se permiten dentro de tus límites.")
permit(principal, action == Action::"order", resource);

@id("otras_operaciones")
@reason("Cancelar órdenes, cauciones, FCI y stop loss se permiten con tu aprobación.")
permit(principal, action == Action::"operate", resource);

@id("aprobar_otras_operaciones")
@nivel("ask")
@reason("Cancelar órdenes, cauciones, FCI y stop loss necesitan tu aprobación.")
forbid(principal, action == Action::"operate", resource)
unless { context.aprobada };

@id("ddjj")
@reason("Aceptar la declaración jurada tiene efecto legal: ningún agente lo hace.")
forbid(principal, action == Action::"accept_ddjj", resource);

@id("modo_de_acceso")
@reason("El modo de acceso de IOL lo cambia solo la persona, desde IOL: ningún agente lo toca.")
forbid(principal, action == Action::"access_mode", resource);

@id("activos_permitidos")
@reason("Ese activo no está entre los que permitiste operar.")
forbid(principal, action == Action::"order", resource)
unless { context.activos_permitidos.contains(context.simbolo) };

@id("tope_por_orden")
@reason("La orden supera tu tope por orden.")
forbid(principal, action == Action::"order", resource)
when { context.monto_ars > context.tope_orden };

@id("tope_diario")
@reason("Con esta orden se supera tu tope diario.")
forbid(principal, action == Action::"order", resource)
when { context.monto_dia + context.monto_ars > context.tope_diario };

@id("horario")
@reason("Fuera del horario de mercado: lunes a viernes de 11 a 17. Se desactiva con el parámetro respetar_horario.")
forbid(principal, action == Action::"order", resource)
when { context.respetar_horario }
unless { context.en_horario };

@id("cooldown")
@reason("Tiene que pasar un rato entre una orden y la siguiente: es el freno a los loops de un agente.")
forbid(principal, action == Action::"order", resource)
when { context.segundos_desde_ultima < context.cooldown };

@id("aprobacion_humana")
@nivel("ask")
@reason("Las órdenes grandes necesitan tu aprobación.")
forbid(principal, action == Action::"order", resource)
when { context.monto_ars > context.umbral_aprobacion && !(context.origen == "estrategia" && context.mandato_autonomo) }
unless { context.aprobada };

@id("mandato_firmado")
@reason("La estrategia no tiene un mandato firmado vigente: la persona la tiene que firmar (o volver a firmar si cambió).")
forbid(principal, action == Action::"order", resource)
when { context.origen == "estrategia" && !context.mandato_firmado };

@id("mandato_vencido")
@reason("El mandato de la estrategia venció.")
forbid(principal, action == Action::"order", resource)
when { context.origen == "estrategia" && context.mandato_vencido };

@id("mandato_activos")
@reason("Ese activo no está en el mandato que firmaste para la estrategia.")
forbid(principal, action == Action::"order", resource)
when { context.origen == "estrategia" && !context.mandato_activos.contains(context.simbolo) };

@id("mandato_tope_orden")
@reason("La orden supera el tope por orden del mandato de la estrategia.")
forbid(principal, action == Action::"order", resource)
when { context.origen == "estrategia" && context.monto_ars > context.mandato_tope_orden };

@id("mandato_tope_diario")
@reason("Con esta orden la estrategia supera su tope diario.")
forbid(principal, action == Action::"order", resource)
when { context.origen == "estrategia" && context.mandato_monto_dia + context.monto_ars > context.mandato_tope_diario };

@id("mandato_solo_limite")
@reason("El mandato solo permite órdenes límite.")
forbid(principal, action == Action::"order", resource)
when { context.origen == "estrategia" && context.mandato_solo_limite && !context.es_limite };

@id("estrategia_no_autonoma")
@nivel("ask")
@reason("La estrategia no es autónoma: cada orden necesita tu aprobación.")
forbid(principal, action == Action::"order", resource)
when { context.origen == "estrategia" && !context.mandato_autonomo }
unless { context.aprobada };
