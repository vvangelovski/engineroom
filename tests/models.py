from django.db import models


class Queue(models.Model):
    name = models.CharField(max_length=50)

    def __str__(self):
        return self.name


class Ticket(models.Model):
    """Something with a team, an owner and a revision, and no users or permissions."""

    team = models.CharField(max_length=20)
    owner = models.CharField(max_length=20)
    queue = models.ForeignKey(Queue, on_delete=models.CASCADE)
    title = models.CharField(max_length=50)
    state = models.CharField(max_length=10, default="open")
    priority = models.IntegerField(default=1)
    secret = models.CharField(max_length=50, default="hush")
    revision = models.PositiveIntegerField(default=1)

    def __str__(self):
        return self.title

    @property
    def queue_name(self):
        return self.queue.name

    def shout(self):
        return self.title.upper()
