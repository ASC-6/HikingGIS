"""Buildable Service Control Manager entry point. It never installs a service."""
from scripts.earth_search_g4_probe import SafeArgumentParser
from .windows_native import run_scm


def main():
    parser = SafeArgumentParser(description='HikingGIS G4 Authority SCM entry')
    parser.add_argument('--scm-config', required=True)
    args = parser.parse_args()
    run_scm(args.scm_config)


if __name__ == '__main__':
    main()
