"""Import a CDSE refresh token locally without echoing it or sending a request."""
from getpass import GetPassWarning, getpass
import sys
import warnings

from app.sentinel_auth import WindowsVault, valid_token


def main():
    try:
        if not sys.stdin.isatty():
            raise OSError('Interactive terminal required')
        with warnings.catch_warnings():
            warnings.simplefilter('error', GetPassWarning)
            token = getpass('粘贴官方 CDSE Refresh Token（输入不会显示）: ').strip()
        if not valid_token(token):
            print('格式不正确。请提供官方 Refresh Token。', file=sys.stderr)
            return 2
        vault = WindowsVault()
        with vault.transaction():
            vault.write(token)
    except (OSError, EOFError, GetPassWarning):
        print('需要当前 Windows 用户的交互式终端和可写的本机加密目录。', file=sys.stderr)
        return 1
    print('已加密保存。回到遥感工作台点击“测试 CDSE 连接”。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
