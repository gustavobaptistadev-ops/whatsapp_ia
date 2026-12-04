# Configuração por negócio — edite um arquivo por cliente.
# No ia_amanda_completo isso era multi-tenant; aqui começa com 1 negócio.
BUSINESS = {
    "name": "Barbearia Exemplo",
    "address": "Águas Claras, Brasília — DF",
    "hours": "seg a sáb, 9h às 20h",
    "owner_phone": "5561999999999",
    "services": [
        {"name": "Corte", "price": 40, "minutes": 40},
        {"name": "Barba", "price": 30, "minutes": 30},
        {"name": "Corte + Barba", "price": 60, "minutes": 60},
    ],
}
