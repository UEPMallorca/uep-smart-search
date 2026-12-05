name: Generador d'Agendes UEP! Mallorca

on:
  workflow_dispatch:
    inputs:
      tipus:
        description: "Quina agenda vols generar ara?"
        required: true
        default: "sabado"
        type: choice
        options:
          - sabado
          - domingo
          - conciertos_semana
          - teatro_semana
          - exposiciones_semana
          - literatura_semana
          - suplement_diumenge
  schedule:
    # Dilluns a les 08:00 UTC (09:00 hora Palma a l'hivern) -> Concerts de la setmana
    - cron: '0 8 * * 1'
    # Dimarts a les 08:00 UTC (09:00 hora Palma) -> Teatre de la setmana
    - cron: '0 8 * * 2'
    # Dimecres a les 08:00 UTC (09:00 hora Palma) -> Exposicions de la setmana
    - cron: '0 8 * * 3'
    # Dijous a les 08:00 UTC (09:00 hora Palma) -> Literatura de la setmana
    - cron: '0 8 * * 4'
    # Divendres a les 08:00 UTC (09:00 hora Palma) -> Agenda del dissabte
    - cron: '0 8 * * 5'
    # Dissabte a les 08:00 UTC (09:00 hora Palma) -> Agenda del diumenge
    - cron: '0 8 * * 6'
    # Diumenge a les 08:00 UTC (09:00 hora Palma) -> Suplement cultural setmanal
    - cron: '0 8 * * 0'

jobs:
  generar:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Instal·lar llibreries
        run: pip install google-genai requests beautifulsoup4

      - name: Executar generador
        env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          WP_USER: ${{ secrets.WP_USER }}
          WP_APP_PASSWORD: ${{ secrets.WP_APP_PASSWORD }}
        run: |
          if [ "${{ github.event_name }}" == "workflow_dispatch" ]; then
            python generador_agenda.py --tipus ${{ github.event.inputs.tipus }}
          elif [ "$(date +%u)" == "1" ]; then
            python generador_agenda.py --tipus conciertos_semana
          elif [ "$(date +%u)" == "2" ]; then
            python generador_agenda.py --tipus teatro_semana
          elif [ "$(date +%u)" == "3" ]; then
            python generador_agenda.py --tipus exposiciones_semana
          elif [ "$(date +%u)" == "4" ]; then
            python generador_agenda.py --tipus literatura_semana
          elif [ "$(date +%u)" == "5" ]; then
            python generador_agenda.py --tipus sabado
          elif [ "$(date +%u)" == "6" ]; then
            python generador_agenda.py --tipus domingo
          elif [ "$(date +%u)" == "7" ]; then
            python generador_agenda.py --tipus suplement_diumenge
          fi
