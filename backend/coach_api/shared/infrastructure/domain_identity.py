"""Compatibility names for Coach tables normalized to coach/profile foreign keys.

Display names are read-only projections. Existing API enrolment IDs are resolved
through the profile's explicit enrolment link, never by equating ID sequences.
"""
from django.db import models
from django.db.models.expressions import Col
from django.db.models.functions import Lower, Trim
from system_audit.writes import AuditedQuerySet


ATTRIBUTES = {'owner_email': ('coach', 'email'), 'owner_name': ('coach', 'name'),
              'learner_email': ('learner', 'email'), 'learner_name': ('learner', 'full_name'),
              'enrolment_id': ('learner', 'enrolment_id')}


class IdentityCol(Col):
    def as_sql(self, compiler, connection):
        from learner_api.models import LearnerProfile, PlacementCoach
        kind, attribute = ATTRIBUTES[self.target.name]
        model = PlacementCoach if kind == 'coach' else LearnerProfile
        table = connection.ops.quote_name(model._meta.db_table)
        outer = compiler.quote_name_unless_alias(self.alias or self.target.model._meta.db_table)
        key = 'coach_id' if kind == 'coach' else 'learner_id'
        return f'(SELECT domain_identity."{attribute}" FROM {table} domain_identity WHERE domain_identity.id={outer}."{key}")', ()


class IdentityDescriptor:
    def __init__(self, field):
        self.field = field

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        name = self.field.name
        if '_identity_' + name in instance.__dict__:
            return instance.__dict__['_identity_' + name]
        if '_pending_' + name in instance.__dict__:
            return instance.__dict__['_pending_' + name]
        kind, attribute = ATTRIBUTES[name]
        if kind == 'coach':
            record = instance.owner_coach if instance.owner_coach_id else None
        else:
            from learner_api.models import LearnerProfile
            record = LearnerProfile.objects.using(instance._state.db or 'default').filter(
                pk=instance.learner_profile_id).only(attribute).first() if instance.learner_profile_id else None
        return getattr(record, attribute, None if name == 'enrolment_id' else '')

    def __set__(self, instance, value):
        instance.__dict__.pop('_identity_' + self.field.name, None)
        instance.__dict__['_pending_' + self.field.name] = value


class IdentityFieldMixin:
    def get_attname_column(self):
        return self.get_attname(), None

    def contribute_to_class(self, cls, name, private_only=False):
        super().contribute_to_class(cls, name, private_only=True)
        setattr(cls, self.attname, IdentityDescriptor(self))

    def get_col(self, alias, output_field=None):
        return IdentityCol(alias, self, output_field)


class IdentityText(IdentityFieldMixin, models.CharField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('max_length', 320)
        kwargs.setdefault('blank', True)
        super().__init__(*args, **kwargs)


class EnrolmentIdentity(IdentityFieldMixin, models.BigIntegerField):
    pass


def coach_id_for(email, using):
    from learner_api.models import PlacementCoach
    matches = list(PlacementCoach.objects.using(using).annotate(key=Lower(Trim('email')))
        .filter(key=str(email or '').strip().lower()).values_list('pk', flat=True)[:2])
    if len(matches) != 1:
        raise ValueError('A unique canonical coach is required to save this record.')
    return matches[0]


class IdentityQuerySet(AuditedQuerySet):
    def only(self, *fields):
        return super().only(*(tuple(field for field in fields if field not in ATTRIBUTES) or ('id',)))

    def defer(self, *fields):
        return super().defer(*(field for field in fields if field not in ATTRIBUTES))

    def update(self, **kwargs):
        if 'owner_email' in kwargs:
            resolved = coach_id_for(kwargs.pop('owner_email'), self.db)
            explicit = kwargs.get('owner_coach_id', getattr(kwargs.get('owner_coach'), 'pk', None))
            if explicit is not None and str(explicit) != str(resolved):
                raise ValueError('Conflicting canonical coach identities.')
            kwargs.pop('owner_coach', None)
            kwargs['owner_coach_id'] = resolved
        if set(kwargs) & set(ATTRIBUTES):
            raise ValueError('Display identity is derived from the canonical profile.')
        if not self.model.owner_handover_supported and {'owner_coach', 'owner_coach_id'} & kwargs.keys():
            owner = kwargs.get('owner_coach_id', getattr(kwargs.get('owner_coach'), 'pk', None))
            if owner is None or hasattr(owner, 'resolve_expression') or self.exclude(owner_coach_id=owner).exists():
                raise ValueError('The canonical coach owner cannot be changed.')
            # Keep the owner predicate in the write as well as the precheck.
            return super(IdentityQuerySet, self.filter(owner_coach_id=owner)).update(**kwargs)
        return super().update(**kwargs)

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        for obj in objs:
            obj.prepare_identity(self.db)
        return super().bulk_create(objs, **kwargs)


class IdentityManager(models.Manager.from_queryset(IdentityQuerySet)):
    def get_queryset(self):
        aliases = {field.name for field in self.model._meta.private_fields if isinstance(field, IdentityFieldMixin)}
        return super().get_queryset().annotate(**{'_identity_' + name: models.F(name) for name in aliases})


class CoachOwned(models.Model):
    owner_handover_supported = False
    owner_coach = models.ForeignKey('learner_api.PlacementCoach', db_column='coach_id',
        on_delete=models.PROTECT, related_name='+', db_index=False)
    owner_email = IdentityText()
    objects = IdentityManager()

    class Meta:
        abstract = True

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        if 'owner_coach_id' in field_names:
            instance._original_owner_coach_id = instance.owner_coach_id
        return instance

    def prepare_identity(self, using):
        pending_email = self.__dict__.get('_pending_owner_email')
        if pending_email:
            resolved = coach_id_for(pending_email, using)
            if self._state.adding and self.owner_coach_id and str(self.owner_coach_id) != str(resolved):
                raise ValueError('Conflicting canonical coach identities.')
            self.owner_coach_id = resolved
        if not self.owner_coach_id:
            raise ValueError('A canonical coach is required to save this record.')
        enrolment_id = self.__dict__.get('_pending_enrolment_id')
        if enrolment_id is not None:
            from learner_api.models import LearnerProfile
            matches = list(LearnerProfile.objects.using(using).filter(enrolment_id=enrolment_id)
                .values_list('pk', flat=True)[:2])
            if len(matches) != 1 or (self.learner_profile_id and self.learner_profile_id != matches[0]):
                raise ValueError('Conflicting or ambiguous learner identity.')
            self.learner_profile_id = matches[0]

    def save(self, *args, **kwargs):
        from django.db import router
        using = kwargs.get('using') or self._state.db or router.db_for_write(type(self), instance=self)
        self.prepare_identity(using)
        if not self._state.adding and not self.owner_handover_supported:
            original = getattr(self, '_original_owner_coach_id', None)
            if original is None:
                original = type(self).objects.using(using).values_list('owner_coach_id', flat=True).get(pk=self.pk)
            if str(self.owner_coach_id) != str(original):
                raise ValueError('The canonical coach owner cannot be changed.')
        if kwargs.get('update_fields') is not None:
            fields = set(kwargs['update_fields'])
            if 'owner_email' in fields:
                fields.add('owner_coach')
            if 'enrolment_id' in fields:
                fields.add('learner_profile_id')
            kwargs['update_fields'] = fields - set(ATTRIBUTES)
        result = super().save(*args, **kwargs)
        self._original_owner_coach_id = self.owner_coach_id
        return result
