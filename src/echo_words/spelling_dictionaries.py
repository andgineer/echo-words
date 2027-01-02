"""The Hunspell dictionaries this app pins and downloads: these are data, not a feature list.

They carry licences of their own, several of them the GPL, so they only ever reach the
server's data directory. The licences are listed in the configuration guide.
"""

from dataclasses import dataclass

from echo_words.languages import CYRILLIC, LATIN

_WOOORM = (
    "https://raw.githubusercontent.com/wooorm/dictionaries/8cfea406b505e4d7df52d5a19bce525df98c54ab"
)
_LIBREOFFICE = (
    "https://raw.githubusercontent.com/LibreOffice/dictionaries"
    "/79195b017e6d70151337856c59e7d13d311d6630"
)


@dataclass(frozen=True)
class SpellingDictionary:
    name: str
    base_url: str
    aff_sha256: str
    dic_sha256: str
    # The script it is written in, where a language has one for each.
    script: str | None = None

    @property
    def files(self) -> tuple[tuple[str, str, str], ...]:
        """Each file's name on disk, its URL and its checksum."""
        return (
            (f"{self.name}.aff", f"{self.base_url}.aff", self.aff_sha256),
            (f"{self.name}.dic", f"{self.base_url}.dic", self.dic_sha256),
        )


def _wooorm(name: str, aff: str, dic: str, script: str | None = None) -> SpellingDictionary:
    return SpellingDictionary(name, f"{_WOOORM}/dictionaries/{name}/index", aff, dic, script)


def _libreoffice(name: str, path: str, aff: str, dic: str) -> SpellingDictionary:
    return SpellingDictionary(name, f"{_LIBREOFFICE}/{path}", aff, dic)


def _github(name: str, path: str, aff: str, dic: str) -> SpellingDictionary:
    return SpellingDictionary(name, f"https://raw.githubusercontent.com/{path}", aff, dic)


# Basque is absent: its dictionary takes longer to load than a reader waits for a lookup.
SPELLING_DICTIONARIES: dict[str, tuple[SpellingDictionary, ...]] = {
    "af": (
        _libreoffice(
            "af",
            "af_ZA/af_ZA",
            "fdfcdd04d700fc4ac94be63930167fa942ee5ffb471b52a6f4e0c68362dd63d2",
            "8d806f90146059ea18b49c2352d188bd27dcc571a06815794facaa176aa5a5de",
        ),
    ),
    "az": (
        _github(
            "az",
            "mozillaz/spellchecker/7f484fc96126919ccdb1f65908558b36a5b43301/dictionaries/az",
            "a2a9a85dcdf83f21d463c6da527d90d306d7f7f0f9f3f479618dc6e02e889aae",
            "9d21f073f7cd8a7b67131b4edc165878579f699ac66eea86d9d5459a65dd16bb",
        ),
    ),
    "be": (
        _libreoffice(
            "be",
            "be_BY/be-official",
            "0a7f8246a352e7eea61f88d44a200a277a8a5dd5b06f1d7725f16138d1b751c1",
            "86237db80ddf5dc68d4319abed4de709a2096835042b332cf323207c13e869cd",
        ),
    ),
    "bg": (
        _wooorm(
            "bg",
            "cb6bfc56d6b1e70c812061086d7ec5ad6aaf6d35acd927a035f1cee0188ea477",
            "44408b1ee50301e8f9a133b0ec92565bb8be49818c444d91821876d447f58906",
        ),
    ),
    "bs": (
        _libreoffice(
            "bs",
            "bs_BA/bs_BA",
            "c25f10c556319c5725ae186e1cef767541214e272422b11fadc519e4c2487ff6",
            "eb6778f2f311dbc71997fe790a28d26ea9d1183ef5579e6ec05f7f7141246cd6",
        ),
    ),
    "ca": (
        _wooorm(
            "ca",
            "bfc7d8412c9450ec63e00d13f2153191a11d04868b14d51cf6c50eace71efdb2",
            "e272aeff4b2d1a92b428a22b52c685292d04936e34dfe7786e27539175cbef2e",
        ),
    ),
    "cs": (
        _wooorm(
            "cs",
            "175e02acb4786042a9c87e3cb6d3746e3a5b3079752118c2d4f0bb2c756ce72b",
            "bbc0a495671c29337279182799e171c173a21ae8968c89dd0fb7c713b40c7832",
        ),
    ),
    "cy": (
        _wooorm(
            "cy",
            "757c350b84889c4d0711c93760509fe532863079262695c069550f9a9c1c5222",
            "ef8f01db311cf17c617377d22b11f6752b01c65f5457820cc04d877bba6b92ff",
        ),
    ),
    "da": (
        _wooorm(
            "da",
            "cb5ef704de0ab8575c883c97981d5d242260c7ebe47b28c15c205443aca15976",
            "9a12345e1881c96f18cc460dbd062e47509571d5f2a2a9bf041da169856dc19e",
        ),
    ),
    "de": (
        _wooorm(
            "de",
            "57fdd1b16aac2131003c91e0cf2a488becb970382a402a9ce089307301cb3ef0",
            "b5c781a0cf6f285fb6b9b8ab02fbea104b987104a1efdda8a835837e89e3ec77",
        ),
    ),
    "en": (
        _wooorm(
            "en",
            "8ae1f19d4840d957728ad90555d5a8dff6cc5c046279c95ff0c00fc0a0136c7b",
            "f0b1a234bd178bdd01875b2a392a9647f888b8fe879f79c52aae62c2759b3647",
        ),
    ),
    "eo": (
        _wooorm(
            "eo",
            "a668bb25baccb39a758692a94325c47195a70fe723fe9875d1b3a3b4545412a5",
            "75b09812254cd6b49c2849ed3b92f1c252117906f5a2ce281d25e1798c437ac1",
        ),
    ),
    "es": (
        _wooorm(
            "es",
            "892039d59db11d747061b81c3a92a52d48ba0e055b5835af1943cbd3c2fba85b",
            "907f786a8ceb3456722b20ad91dd4dbe99c5c16e45015ea63155e36f26b06d2c",
        ),
    ),
    "et": (
        _wooorm(
            "et",
            "f568a1003d9d49d377e87e35a4b712a243b4490ef0647992c85169d46ed948e3",
            "237ff31093ec03c7f992919b8e7c9a4d3df90cdef9859edab571ebff42c9f5e8",
        ),
    ),
    "fi": (
        _github(
            "fi",
            "mhavo/suomen-kieliavut/538f91e2c296f1466dcfd5e24400b38f46f4d76f"
            "/dict/myspell-fi-0.7/fi-FI",
            "1cc37b815e179a655c5312b4a70d58596c2bfc541590215ae6e7815efa8b572c",
            "7e9ab3d034fe321f061b9a04aad9b12313335149c648a82fb28846ed2f033f80",
        ),
    ),
    "fr": (
        _wooorm(
            "fr",
            "05a735d34c912e4e381ff08ee7c747923ccf5cf9dca81d8467982fa1ca51c2b7",
            "984e933237bc1224a48f42828233be9b03228260ef67aa8e2bdddcd03a26230d",
        ),
    ),
    "ga": (
        _wooorm(
            "ga",
            "1c48edbeb0e4225e612bb92d21f819fec58c9121b236db5ac0bba458982623b7",
            "3ca59ca30da8875020f83697d9f817d44b4efa02d78fe9fb52a2c5a86527349d",
        ),
    ),
    "gl": (
        _wooorm(
            "gl",
            "e2abc4122548c5f9e914fbbbcbebad3486b1492ac352fef72b95be93e32a0617",
            "ca5f8d735a13225c1dabab042ddac8c58fd5e820ffba807ba8024d0fa0a68170",
        ),
    ),
    "hr": (
        _wooorm(
            "hr",
            "230a7f0ca65159ecf8f3eea4afd79f7436415e83129b1d6b2424892074d8194d",
            "fb436f3a758cd4faf9ef4cd5c2e6e2a1e3abe535ee183095a2f59fd18dad0731",
        ),
    ),
    "hu": (
        _wooorm(
            "hu",
            "da5cecde3c1afb67990030f1ffe8fb9859983c9305fc207abeb5475f8f002237",
            "3ac7aa0a100cabadddb4ace6c72ea3dcd6a5535aef63c8bf94f14073a71decd5",
        ),
    ),
    "id": (
        _libreoffice(
            "id",
            "id/id_ID",
            "c625d5b237a489c452cf1f9c666600103e8093667dff89e7030a24217995dc79",
            "775ff17a52801f3d2ee80120952fb44cc9bac6c3cf61740de775e439851a5803",
        ),
    ),
    "is": (
        _wooorm(
            "is",
            "0168050c64a369c55b5aeb61f9dfe484d2aa7512d78bb3fa36779ea24b467c50",
            "8447594fd7eb1d6d43725c4ca49b00d3f00c4c4f3ac2f2b6dfe3f56eb211d280",
        ),
    ),
    "it": (
        _wooorm(
            "it",
            "5770cd3e16d494c045b4a9a4a9fcd7962577e642d0384a7129c020a12cdd2c79",
            "b1348fbdb6f441ea9dd7e33b2cfcb96ead39ccd5e48bf894972774cd5aa86abb",
        ),
    ),
    "kk": (
        _github(
            "kk",
            "iDynbek/hunspell-kk/24960e71867425cd0d1706db1cfdc5f6f26cc87f/dict/kk_KZ",
            "5d1a87d74e3545c18118f8b4ee66395bfc3089b700f92e4dd9883779b609f557",
            "599a5cc0dcaa08040c0cd4417f4c1aeb898841fac993d7936f6e1b5330d05621",
        ),
    ),
    "la": (
        _wooorm(
            "la",
            "6d78952f21ddd6158227544d573958a3d05b759c6219a2e1ac924daf24210e71",
            "8e0910e623800110cf9cc70b6adaea813857d02916b7c9a7dd9d9e9dd72a98ef",
        ),
    ),
    "lt": (
        _wooorm(
            "lt",
            "79c6f8304490d1c8b27ec93e509b2f635d9bb21d45a2d41c15162b18c8ff897c",
            "a751750b040623cf408cf1a3b6f6336141b55ac9519e54068dbeaa52eb395ccd",
        ),
    ),
    "lv": (
        _wooorm(
            "lv",
            "a11f646c6905d6c96f3218ada4a6cf84129c9e6169720ac1a17f1707940a2890",
            "bf7d054e28bc5e44df19410f3ed9d5fd8d6a4d8c051676650388c4e8d65c3148",
        ),
    ),
    "mk": (
        _wooorm(
            "mk",
            "4774871b7cafa2d59bd2f539be7a2293f4aa2b2e2a331f1d11f8bcb849b4105e",
            "5008053d3b4e4be163c32b23a9d0551ae7aefceaa7d0760c07f2ebc10af7afb5",
        ),
    ),
    "mn": (
        _wooorm(
            "mn",
            "a9cca137eecec85b99894abdbe1935ebf9bccae5767f9736538741c72818a5a5",
            "0fe948e7d1824596fd9e6b4f7ee319c4fc2d8cc3e7fb7fea4961bf33e82adfd3",
        ),
    ),
    "ms": (
        _github(
            "ms",
            "fakhrullah/MalayLanguage/3708b38d904b0e36934f92422222c454b1e38756/ms_MY",
            "4ff67ba40ffbeb7d61e7a0e47f92c978d3495e73a7b3f57b2d5e3b7e7223294b",
            "99333684ccf14f2db7fe7fafa3103e0a4ae2050b4a0c0729847c0e2b1dce813b",
        ),
    ),
    "nl": (
        _wooorm(
            "nl",
            "b430d9cf5f4170d9e5072397927e1402b34aa877d1f4c8fbc00dab6370d87312",
            "be192fdc36efd39dde0fb9a5a113143e0a906782e81ed68a74a710edced378d0",
        ),
    ),
    "no": (
        _wooorm(
            "nb",
            "515a1e5f32ffa555d253c827830420dc5bb1d9a59ea9f720729acb0874c6a8c3",
            "e97fdf7f441b3c46e1d0761a8ad25fa1883d0977d70ea8cb04751cb1c47fa10e",
        ),
        _wooorm(
            "nn",
            "e50821655063f5680a3e4cf775b0a69c87de74bd6d2bbbb5da14ff8de4633beb",
            "eaf1dc7ee7c848358df9aa231640b054ca4e388f2a870185528e4b229626faa6",
        ),
    ),
    "pl": (
        _wooorm(
            "pl",
            "de7b54a8fa37562d58b481cf3d87a63e3dcc2d74021f6403eb0e4f5df9ecc225",
            "74b6155391025419967c26913541b55b36d58e80b1028037d4a0b8ddcb18d0b7",
        ),
    ),
    "pt": (
        _wooorm(
            "pt",
            "a9f3621b94eb4d6838474bf9982027758e77dcb248815f49409b1a4a477dbd27",
            "32e2edd83541d58613bcc83ef731a79aadf85ed57e977a16c6b5f711a7a36cee",
        ),
    ),
    "ro": (
        _wooorm(
            "ro",
            "3ee127a667bdec829faee546ae32033e8f10f7c63117f9b572ef03ad9df2b76b",
            "c26a9356f598a0ae89e7be650f6bdd9ba70acce66b41d7ab14c0c68639b6ed33",
        ),
    ),
    "ru": (
        _wooorm(
            "ru",
            "38ce7d4af78e211e9bafe4bf7e3d6a2c420591136cb738ec6648f8fdf6524cd7",
            "f6047416a0204adbecf3a451b874ec8a97ee37e2cbc714466ef04d8dbcc0d6fc",
        ),
    ),
    "sk": (
        _wooorm(
            "sk",
            "a79dc992b849aa2355db38eea9c4722239993639d77bc81c9c1aa79f213e723c",
            "b6cdb6fb512c44881cc91329aea0b179840f5f9a3e6cb024c2ab8547f96f5d94",
        ),
    ),
    "sl": (
        _wooorm(
            "sl",
            "511043a4f9c64a966599e3d53fa1f4e9a172a87de4a7a0c2cf327098a3a605d1",
            "5bac615dbd301ddbefbdaafdae242a89e46605916d77958df22778e770a95b9e",
        ),
    ),
    "sq": (
        _libreoffice(
            "sq",
            "sq_AL/sq_AL",
            "d20b6a23431d28fe6d4e6327eedf846dbed1c3ffbb9574fdcfed4ec308422010",
            "8fba63fcf7320910803739cc2f0475224a7e8f38f696963d0968e6122a7c0343",
        ),
    ),
    "sr": (
        _wooorm(
            "sr",
            "10e11edbd55742975f0720b26a2b6669187e9b91fabc5063ee81f0db2f73279f",
            "8bdbbe464f20a5a600ccad1ff0257883c42bb6170a55440d45b4b39e002f433a",
            script=CYRILLIC,
        ),
        _wooorm(
            "sr-Latn",
            "9112fdbd53c8a20ac06397e736884450d61df0c6c5be6f5512210ed58229f939",
            "a41302b3e707c7a344560bc7df6db739db254f87be0442108a68f4ed2a34782d",
            script=LATIN,
        ),
    ),
    "sv": (
        _wooorm(
            "sv",
            "ff8ddb979daa9f128e7489ece5edd666ada7af787933221543b7cecb2b3ed478",
            "540ff8d0d9b05aae66dd919625d3a0bd25026d1e157027e6602e5dd11a07b645",
        ),
    ),
    "sw": (
        _libreoffice(
            "sw",
            "sw_TZ/sw_TZ",
            "1626aaf2b428ebcc6112abe742e95d4ebcc6576af65fad3ba2d32ddb403f3049",
            "e17d7c89fc5479198692d73aef8c23edd20d441347311a79befd67f79be62c28",
        ),
    ),
    "tg": (
        _github(
            "tg",
            "ImloYor/dictionary/de2fc27085ada6d8677e1a81cd396edc3e4fdaa2/tg_TJ",
            "77539aac9ae4a2c128224c812b9fdfaa449abbe262cd410b3416b7a034178206",
            "e4bd243af79fcc8e4e6942f9eb79da0d7928cedecc7551c4376a16412bcfdf5c",
        ),
    ),
    "tr": (
        _wooorm(
            "tr",
            "6a390c79b054ad427cf9a6bf6de43463953cc1918e7f727e9dd4ebd4f9702f42",
            "dc1d8f7724f4aefd117274678de431e4ea1765f2e02e6983b6ca48cbf5a7fc7c",
        ),
    ),
    "uk": (
        _wooorm(
            "uk",
            "4243327a3aa19c6db5a4fb2e0c4e3eba6ad26e7ccb8a3f4e634c28d9a2d18956",
            "48cbe32567a2c3c98f83d437bcd84ad3c11310e9df4d6c15d888b1e67654be31",
        ),
    ),
    "uz": (
        _github(
            "uz",
            "uzbek-net/uz-hunspell/8a1c3b2786da50568913c1481b50b643bfa96ec8/uz_UZ",
            "511e80a3876772f8ed1764810b14ffed51bba552e8d541064279801520a04872",
            "6ff0ae0c80286b93e826e4c7586378bca53316e84daba9caffa39507d6d1bc0b",
        ),
    ),
    "vi": (
        _wooorm(
            "vi",
            "0d836ebf1d4f1e9964d931fbb76464b24037b71995c73784166a07c43e2a7ae5",
            "9c56725b43e66de33d28aac8e58124e38247c8b2be34a8469b3113169110256c",
        ),
    ),
}
