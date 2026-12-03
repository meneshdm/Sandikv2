from sandik.utils.exceptions import Sandikv2UtilsException


class DebtRequestException(Sandikv2UtilsException):
    pass


class InvalidDebtRequest(DebtRequestException):
    pass


class DebtRequestIsNotWaiting(DebtRequestException):
    pass
