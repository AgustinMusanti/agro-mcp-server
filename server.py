"""Punto de entrada para Claude Desktop: `python server.py`.

Agrega la raíz del proyecto al path para no depender del directorio de trabajo
ni de instalar el paquete.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agro_mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
