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
when { context.monto_ars > context.umbral_aprobacion }
unless { context.aprobada };
